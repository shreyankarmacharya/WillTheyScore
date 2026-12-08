"""The reinforcement learning agent that nudges forecasts for recent form.

For each player the base model gives a probability p_base. The agent keeps one
number per player, the offset b (on the logit scale), and the published forecast
is p = sigmoid(logit(p_base) + b). b starts at 0 each season.

After each gameweek in which the player appeared, the agent compares how the
player has scored recently with what the base model expected (the evidence e)
and picks how far to move b toward it:

    b <- clip(b + alpha * (e - b), +-1.5),    alpha in {0, 0.05, 0.1, 0.2, 0.4}

alpha = 0 trusts the base model; alpha = 0.4 chases recent form. The reward is
how much the forecast beat the base model (Brier score) on the player's next
appearances. Training is tabular double Q-learning. The evidence is centred so
that its average over the training seasons is zero for each role.

No decision uses information from after its deadline:
* a decision is made at a gameweek deadline if it is the player's first of the
  season or they have appeared since the previous decision;
* the state and the evidence use only matches that kicked off before it;
* the reward comes only from matches that kicked off after it.

State, 3 x 3 x 3 x 3 = 81 cells: number of past appearances, how surprising
recent results were against the agent's own forecasts, role (share of matches
started) and the current b.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

ALPHAS = np.array([0.0, 0.05, 0.1, 0.2, 0.4])
B_CLIP = 1.5
E_CLIP = 1.5
B_NEAR0 = 0.1          # |b| <= 0.1 counts as "near 0"
W_MAX = 8              # longest window of recent appearances
N_STATES = 81
ROLE = "start_rate"
EPS = 1e-6


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def logit(p):
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


def signal(y, xg):
    """Evidence from one appearance: half goals, half chance quality; goals only if xG is missing."""
    y = np.asarray(y, float)
    xg = np.asarray(xg, float)
    return np.where(np.isnan(xg), y, 0.5 * y + 0.5 * (1.0 - np.exp(-np.nan_to_num(xg))))


def bucket(x, edges):
    return np.digitize(x, edges)  # 0, 1, 2


# ----------------------------------------------------------------------------
# Environment
# ----------------------------------------------------------------------------

@dataclass
class Env:
    """Arrays for a set of player-seasons. Built by build_env."""
    # appearances (matches with minutes > 0)
    a_s: np.ndarray
    a_y: np.ndarray
    a_pb: np.ndarray
    a_kick: np.ndarray
    a_season: np.ndarray
    # decisions, sorted by deadline
    d_dl: np.ndarray
    d_episode: np.ndarray
    d_season: np.ndarray
    d_cnt: np.ndarray
    d_role: np.ndarray
    d_win: np.ndarray          # recent appearances before the deadline, most recent last, -1 = none
    d_seg: np.ndarray          # appearances that this decision's b forecasts
    d_prev: np.ndarray
    d_next: np.ndarray
    batches: list              # decisions grouped by deadline
    n_episodes: int
    decisions: pd.DataFrame    # code, season, dl

    def e(self, W: int, centre: "Centre | None" = None) -> np.ndarray:
        """Evidence against the base model over the last W appearances, clipped.

        With a Centre, the training average for the player's role is subtracted.
        Decisions with no earlier appearance keep e = 0."""
        idx = self.d_win[:, -W:]
        ok = idx >= 0
        j = np.where(ok, idx, 0)
        pb = self.a_pb[j]
        num = np.where(ok, self.a_s[j] - pb, 0).sum(1)
        den = np.where(ok, pb * (1 - pb), 0).sum(1)
        raw = np.clip(np.where(den > 0, num / np.maximum(den, EPS), 0.0), -E_CLIP, E_CLIP)
        if centre is None:
            return raw
        assert centre.W == W, (centre.W, W)
        shift = np.asarray(centre.c, float)[bucket(self.d_role, centre.role_edges)]
        return np.where(den > 0, np.clip(raw - shift, -E_CLIP, E_CLIP), 0.0)

    def has_evidence(self, W: int) -> np.ndarray:
        return (self.d_win[:, -W:] >= 0).any(1)


def _utc_ns(times: pd.Series) -> np.ndarray:
    """Timestamps as UTC nanoseconds since the epoch."""
    return pd.to_datetime(times, utc=True).dt.tz_convert(None).to_numpy("datetime64[ns]").astype("int64")


def build_env(apps: pd.DataFrame, slots: pd.DataFrame, episode_seasons) -> Env:
    """apps: one row per appearance (code, season, round, kickoff_time, y, xg, pb).
    slots: one row per next-gameweek target, played or not (code, season, round,
    deadline, prior_apps, start_rate). An episode is one player in one season."""
    apps = apps.sort_values(["kickoff_time", "code"]).reset_index(drop=True)
    seasons = sorted(set(apps["season"]) | set(slots["season"]))
    sid = {s: i for i, s in enumerate(seasons)}
    a_kick = apps["kickoff_time"].astype("int64").to_numpy() if apps["kickoff_time"].dtype.kind == "i" else \
        _utc_ns(apps["kickoff_time"])
    a_season = apps["season"].map(sid).to_numpy()

    sl = (slots[slots["season"].isin(episode_seasons)]
          .groupby(["code", "season", "round"], as_index=False)
          .agg(deadline=("deadline", "first"), prior_apps=("prior_apps", "first"), role=(ROLE, "first"))
          .sort_values(["code", "season", "deadline"]).reset_index(drop=True))
    sl["dl_ns"] = _utc_ns(sl["deadline"])

    apps["i"] = np.arange(len(apps))
    by_slot = apps.groupby(["code", "season", "round"])["i"].apply(list).to_dict()
    by_code = apps.groupby("code")["i"].apply(np.array).to_dict()

    rows = []
    for (code, season), g in sl.groupby(["code", "season"], sort=False):
        ai = by_code.get(code, np.array([], int))
        ak = a_kick[ai] if len(ai) else np.array([], np.int64)
        last_dl = None
        pending_seg = None
        for r in g.itertuples(index=False):
            d = r.dl_ns
            new_apps = True if last_dl is None else bool(((ak >= last_dl) & (ak < d)).any())
            seg_here = by_slot.get((code, season, r.round), [])
            if new_apps:
                w = ai[ak < d][-W_MAX:]
                rows.append({"code": code, "season": season, "dl": d, "cnt": r.prior_apps,
                             "role": r.role, "win": w, "seg": list(seg_here)})
                pending_seg = rows[-1]["seg"]
                last_dl = d
            else:
                pending_seg.extend(seg_here)

    K = len(rows)
    R = max([len(x["seg"]) for x in rows] + [1])
    d_win = -np.ones((K, W_MAX), int)
    d_seg = -np.ones((K, R), int)
    for k, x in enumerate(rows):
        if len(x["win"]):
            d_win[k, -len(x["win"]):] = x["win"]
        if x["seg"]:
            d_seg[k, :len(x["seg"])] = x["seg"]
    dec = pd.DataFrame({"code": [x["code"] for x in rows], "season": [x["season"] for x in rows],
                        "dl": [x["dl"] for x in rows]})
    dec["episode"] = dec.groupby(["code", "season"], sort=False).ngroup()
    order = np.lexsort((dec["code"].to_numpy(), dec["dl"].to_numpy()))  # chronological
    dec = dec.iloc[order].reset_index(drop=True)
    d_win, d_seg = d_win[order], d_seg[order]
    cnt = np.array([rows[k]["cnt"] for k in order], float)
    role = np.array([rows[k]["role"] for k in order], float)
    ep = dec["episode"].to_numpy()
    d_prev = -np.ones(K, int)
    d_next = -np.ones(K, int)
    last = {}
    for k in range(K):
        if ep[k] in last:
            d_prev[k] = last[ep[k]]
            d_next[last[ep[k]]] = k
        last[ep[k]] = k
    dl = dec["dl"].to_numpy()
    _, starts = np.unique(dl, return_index=True)

    env = Env(a_s=signal(apps["y"], apps["xg"]), a_y=apps["y"].to_numpy(float), a_pb=apps["pb"].to_numpy(float),
              a_kick=a_kick, a_season=a_season, d_dl=dl, d_episode=ep,
              d_season=dec["season"].map(sid).to_numpy(), d_cnt=cnt, d_role=role, d_win=d_win, d_seg=d_seg,
              d_prev=d_prev, d_next=d_next, batches=np.split(np.arange(K), starts[1:]),
              n_episodes=int(ep.max()) + 1 if K else 0, decisions=dec)
    check_env_timing(env)
    return env


def check_env_timing(env: Env) -> None:
    """Leakage guards: states use earlier matches only; rewards come from matches after the decision."""
    w = env.d_win
    ok = w >= 0
    if ok.any():
        kick = np.where(ok, env.a_kick[np.where(ok, w, 0)], np.iinfo(np.int64).min)
        assert (kick.max(1) < env.d_dl).all(), "state window uses an appearance at/after the deadline"
    s = env.d_seg
    ok = s >= 0
    if ok.any():
        kick = env.a_kick[np.where(ok, s, 0)]
        lo = np.where(ok, kick, np.iinfo(np.int64).max).min(1)
        assert (lo >= env.d_dl).all(), "reward uses a fixture that kicked off before the action"
        nxt = np.where(env.d_next >= 0, env.d_dl[np.maximum(env.d_next, 0)], np.iinfo(np.int64).max)
        hi = np.where(ok, kick, np.iinfo(np.int64).min).max(1)
        assert (hi < nxt).all(), "reward fixture kicks off after the next decision deadline"


# ----------------------------------------------------------------------------
# State
# ----------------------------------------------------------------------------

@dataclass
class Bins:
    """Edges that split each state feature into three levels."""
    cnt: tuple
    surprise: tuple
    role: tuple

    def to_dict(self):
        return {"evidence_count": list(self.cnt), "surprise": list(self.surprise),
                "role_start_rate": list(self.role), "b": [-B_NEAR0, B_NEAR0]}

    @classmethod
    def from_dict(cls, d: dict) -> "Bins":
        return cls(tuple(d["evidence_count"]), tuple(d["surprise"]), tuple(d["role_start_rate"]))


def fit_bins(env: Env, W: int) -> Bins:
    q = [1 / 3, 2 / 3]
    return Bins(tuple(np.quantile(env.d_cnt, q)), tuple(np.quantile(env.e(W), q)),
                tuple(np.quantile(env.d_role, q)))


@dataclass
class Centre:
    """One constant per role, subtracted from the evidence for a window of W appearances."""
    W: int
    role_edges: tuple
    c: tuple

    def to_dict(self):
        return {"W": int(self.W), "role_edges": [float(x) for x in self.role_edges],
                "c": [float(x) for x in self.c]}

    @classmethod
    def from_dict(cls, d: dict) -> "Centre":
        return cls(int(d["W"]), tuple(d["role_edges"]), tuple(d["c"]))


def _post_clip_zero(x: np.ndarray) -> float:
    """c such that mean(clip(x - c, +-E_CLIP)) = 0, by bisection."""
    lo, hi = -2 * E_CLIP, 2 * E_CLIP
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if np.clip(x - mid, -E_CLIP, E_CLIP).mean() > 0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def fit_centre(env: Env, W: int, bins: Bins) -> Centre:
    """Fitted on the training environment only."""
    raw = env.e(W)
    has = env.has_evidence(W)
    role = bucket(env.d_role, bins.role)
    c = tuple(float(_post_clip_zero(raw[has & (role == k)])) for k in range(3))
    return Centre(W, tuple(float(x) for x in bins.role), c)


def state_index(cnt_b, sur_b, role_b, b_b):
    return ((cnt_b * 3 + sur_b) * 3 + role_b) * 3 + b_b


def b_bucket(b):
    return np.where(b < -B_NEAR0, 0, np.where(b > B_NEAR0, 2, 1))


# ----------------------------------------------------------------------------
# Acting and learning
# ----------------------------------------------------------------------------

def _batch_update(Q, s, a, target, lr):
    """One step per visited cell toward the mean target of the decisions at one deadline.

    Hundreds of players decide at the same deadline, so a step per player would leave
    each value an average of only the last few noisy rewards."""
    if len(s) == 0:
        return
    cell = s * Q.shape[1] + a
    u, inv, n = np.unique(cell, return_inverse=True, return_counts=True)
    mean_t = np.bincount(inv, weights=target, minlength=len(u)) / n
    flat = Q.reshape(-1)
    flat[u] += lr * (mean_t - flat[u])


def simulate(env: Env, W: int, bins: Bins, Q: np.ndarray, centre: Centre | None = None, train: bool = False,
             eps: float = 0.0, lr: float = 0.05, gamma: float = 0.9, rng: np.random.Generator | None = None) -> dict:
    """One chronological pass over every episode.

    Q has shape (2, states, actions): the two tables of double Q-learning. The agent acts on
    their sum. With train=True it explores (epsilon-greedy) and updates Q in place; a coin
    flip picks which table each sample updates, and the other table values the next state.
    Returns b (after the action), action, reward and state for every decision."""
    rng = rng or np.random.default_rng(0)
    K = len(env.d_dl)
    e = env.e(W, centre)
    b_ep = np.zeros(env.n_episodes)              # current b of each episode
    b_used = np.zeros(len(env.a_s))              # b under which each appearance was forecast
    b_out = np.zeros(K)
    act = np.zeros(K, int)
    rew = np.zeros(K)
    st = np.zeros(K, int)
    cb = bucket(env.d_cnt, bins.cnt)
    rb = bucket(env.d_role, bins.role)
    win = env.d_win[:, -W:]
    for batch in env.batches:
        ep = env.d_episode[batch]
        # state: earlier appearances only, compared with the agent's own forecasts
        idx = win[batch]
        ok = idx >= 0
        j = np.where(ok, idx, 0)
        pb = env.a_pb[j]
        same = ok & (env.a_season[j] == env.d_season[batch][:, None])
        pa = sigmoid(logit(pb) + np.where(same, b_used[j], 0.0))
        num = np.where(ok, env.a_s[j] - pa, 0).sum(1)
        den = np.where(ok, pa * (1 - pa), 0).sum(1)
        sur = np.where(den > 0, num / np.maximum(den, EPS), 0.0)
        b_prev = b_ep[ep]
        s = state_index(cb[batch], bucket(sur, bins.surprise), rb[batch], b_bucket(b_prev))
        st[batch] = s
        # learn from the previous decision of these players, whose reward is now known
        if train:
            pk = env.d_prev[batch]
            has = pk >= 0
            if has.any():
                coin = rng.random(int(has.sum())) < 0.5
                sn = s[has]
                aA = Q[0][sn].argmax(1)
                aB = Q[1][sn].argmax(1)
                tgt = rew[pk[has]] + gamma * np.where(coin, Q[1][sn, aA], Q[0][sn, aB])
                ps, pact = st[pk[has]], act[pk[has]]
                _batch_update(Q[0], ps[coin], pact[coin], tgt[coin], lr)
                _batch_update(Q[1], ps[~coin], pact[~coin], tgt[~coin], lr)
        # act; ties (for example unvisited states) go to the smallest alpha
        q = (Q[0] + Q[1])[s]
        if train:
            a = (q + 1e-12 * rng.random(q.shape)).argmax(1)
            explore = rng.random(len(batch)) < eps
            a = np.where(explore, rng.integers(0, len(ALPHAS), len(batch)), a)
        else:
            a = q.argmax(1)
        act[batch] = a
        b_new = np.clip(b_prev + ALPHAS[a] * (e[batch] - b_prev), -B_CLIP, B_CLIP)
        b_ep[ep] = b_new
        b_out[batch] = b_new
        # reward on the appearances this b is published for
        seg = env.d_seg[batch]
        okr = seg >= 0
        jr = np.where(okr, seg, 0)
        b_used[jr[okr]] = np.broadcast_to(b_new[:, None], seg.shape)[okr]
        pbr, yr = env.a_pb[jr], env.a_y[jr]
        par = sigmoid(logit(pbr) + b_new[:, None])
        rew[batch] = np.where(okr, (pbr - yr) ** 2 - (par - yr) ** 2, 0).sum(1)
        # a player's last decision of the season has no next state
        if train:
            term = env.d_next[batch] < 0
            if term.any():
                coin = rng.random(int(term.sum())) < 0.5
                s_t, a_t, r_t = s[term], a[term], rew[batch][term]
                _batch_update(Q[0], s_t[coin], a_t[coin], r_t[coin], lr)
                _batch_update(Q[1], s_t[~coin], a_t[~coin], r_t[~coin], lr)
    return {"b": b_out, "action": act, "reward": rew, "state": st}


def train_q(env: Env, W: int, bins: Bins, gamma: float, seed: int, centre: Centre | None = None,
            passes: int = 50, eps_start: float = 0.3, eps_end: float = 0.05, lr: float = 0.05) -> np.ndarray:
    rng = np.random.default_rng(seed)
    Q = np.zeros((2, N_STATES, len(ALPHAS)))
    for p in range(passes):
        eps = eps_start + (eps_end - eps_start) * p / max(passes - 1, 1)
        simulate(env, W, bins, Q, centre=centre, train=True, eps=eps, lr=lr, gamma=gamma, rng=rng)
    return Q


def b_for_rows(env: Env, b: np.ndarray, rows: pd.DataFrame) -> np.ndarray:
    """b in effect for each forecast row (code, season, deadline): from the latest decision of
    the same player-season at or before that deadline, otherwise 0."""
    dec = env.decisions[["code", "season", "dl"]].copy()
    dec["b"] = b
    r = rows[["code", "season", "deadline"]].copy()
    r["dl"] = _utc_ns(r["deadline"])
    r["_i"] = np.arange(len(r))
    r = r.sort_values("dl")
    dec = dec.sort_values("dl")
    m = pd.merge_asof(r, dec, on="dl", by=["code", "season"], direction="backward")
    out = np.zeros(len(rows))
    out[m["_i"].to_numpy()] = m["b"].fillna(0.0).to_numpy()
    return out
