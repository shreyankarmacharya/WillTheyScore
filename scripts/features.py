#!/usr/bin/env python3
"""Point-in-time feature builder.

For every MID/FWD player-fixture (target seasons 2022-23 onward) and every
horizon h in 1..3, the forecast is "issued" at the deadline of the gameweek
h-1 rounds before the target's gameweek. Every feature is computed from rows
with ``kickoff_time < deadline`` only (strict), via ``pd.merge_asof(...,
allow_exact_matches=False)``. ``tests/test_leakage.py`` checks this.

Writes data/processed/features.parquet. One row per (code, fixture, horizon),
for ALL MID/FWD rows (including non-appearances), so the row set never depends
on outcomes. The model uses ``appeared`` rows (minutes > 0).

Deadline proxy: FPL deadline = first kickoff of the round - 90 min. The archive
has no historical deadline times; the exact value doesn't matter for leakage
because every feature uses kickoff < deadline <= first kickoff of the round.

Leakage-free priors: shrinkage targets come from the 2016-17 -> 2021-22 seasons
only, which are earlier than every target row this file produces.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PROC = ROOT / "data" / "processed"
FEATURES_PATH = PROC / "features.parquet"

TARGET_SEASONS = ["2022-23", "2023-24", "2024-25", "2025-26", "2026-27"]
PRIOR_SEASONS = ["2016-17", "2017-18", "2018-19", "2019-20", "2020-21", "2021-22"]
HORIZONS = (1, 2, 3)
DEADLINE_OFFSET = pd.Timedelta(minutes=90)

# Window sizes / pseudo-counts
N_APPS_GOALS = 20     # last N appearances for goals/90
N_APPS_XG = 10        # last N appearances with real xG for xG/90
N_ROWS = 10           # last N squad rows (incl. 0-minute rows) for start rate / minutes
N_ROWS_SHORT = 3      # short window for minutes trend
K_XG = 3.0            # pseudo-90s of prior for xG/90
K_GOALS = 5.0         # pseudo-90s of prior for goals/90
K_START = 3.0         # pseudo-rows of prior for start rate
TEAM_HALFLIFE = 10.0  # team matches
K_TEAM = 5.0          # pseudo-matches of prior for team strength
N_APPS_MINS = 10      # last N appearances for expected minutes *when playing*
K_MINS = 3.0          # pseudo-appearances of prior for expected minutes
N_APPS_LONG = 38      # last N appearances for the long-run rates (v2-long)
K_LONG = 10.0         # pseudo-90s of prior for the long-run rates (the model re-shrinks with its own value)

FEATURE_COLS = [
    "xg90", "goals90", "start_rate", "mins_avg", "mins_trend",
    "team_att", "team_att_sot", "opp_def", "opp_def_sot",
    "home", "is_fwd", "log_apps", "newcomer",
]
#   log_exp_mins      log(expected minutes per appearance / 90): last 10 appearances, shrunk
#                     to the position's prior. Separates starters (~80') from subs (~20').
#   log_xg_match      log(expected xG in this match): xG/90 x expected minutes/90 x team attack
#                     x opponent defence.
#   *_long            the same rates over the last 38 appearances, shrunk much harder: a
#                     player's long-run level, not their recent form.
# the inputs of the base model:
BASE_COLS = ["xg90_long", "goals90_long", "start_rate", "log_exp_mins", "log_xg_match_long",
             "team_att", "team_att_sot", "opp_def", "opp_def_sot",
             "home", "is_fwd", "log_apps", "newcomer"]
# raw, unshrunk inputs kept so the model can re-shrink the long-run rates
LONG_RAW_COLS = ["x_xg38", "x_mins38", "a_goals38", "a_mins38", "g90_prior"]
MATCH_COLS = ["exp_mins", "log_exp_mins", "log_xg_match", "xg90_long", "goals90_long", "log_xg_match_long"]
KEY_COLS = ["code", "season", "fixture", "horizon"]


def split_of(season: pd.Series, rnd: pd.Series) -> pd.Series:
    """Train/val/test split by target fixture."""
    out = pd.Series("other", index=season.index)
    out[(season == "2022-23") & (rnd >= 16)] = "train"
    out[season == "2023-24"] = "train"
    out[season == "2024-25"] = "val"
    out[season == "2025-26"] = "test"
    out[season == "2026-27"] = "live"
    return out


# ----------------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------------

def load_inputs() -> tuple[pd.DataFrame, pd.DataFrame]:
    pf = pd.read_parquet(PROC / "fpl_player_fixture.parquet")
    tf = pd.read_parquet(PROC / "team_fixtures.parquet")
    pf = pf[pf["position"].isin(["GK", "GKP", "DEF", "MID", "FWD"])].copy()
    pf["position"] = pf["position"].replace({"GKP": "GK"})
    # Team names (stable across seasons) from the football-data join.
    names = tf[["season", "fixture", "HomeTeam", "AwayTeam"]].dropna(subset=["fixture"])
    names = names.assign(fixture=names["fixture"].astype("int64"))
    pf = pf.merge(names, on=["season", "fixture"], how="left")
    pf["team"] = np.where(pf["was_home"], pf["HomeTeam"], pf["AwayTeam"])
    pf["opp"] = np.where(pf["was_home"], pf["AwayTeam"], pf["HomeTeam"])
    pf = pf.drop(columns=["HomeTeam", "AwayTeam"])
    pf["code"] = pf["code"].astype("int64")
    return pf, tf


def deadlines(pf: pd.DataFrame) -> pd.DataFrame:
    """One row per (season, round): deadline proxy and position within season."""
    d = (pf.groupby(["season", "round"])["kickoff_time"].min()
         .rename("first_kickoff").reset_index().sort_values(["season", "first_kickoff"]))
    d["deadline"] = d["first_kickoff"] - DEADLINE_OFFSET
    d["gw_idx"] = d.groupby("season").cumcount()
    return d


# ----------------------------------------------------------------------------
# Priors (pre-2022-23 only)
# ----------------------------------------------------------------------------

def priors(pf: pd.DataFrame, tf: pd.DataFrame) -> dict:
    old = pf[pf["season"].isin(PRIOR_SEASONS) & pf["position"].isin(["MID", "FWD"])]
    apps = old[old["minutes"] > 0]
    g90 = (apps.groupby("position")["goals_scored"].sum()
           / apps.groupby("position")["minutes"].sum() * 90).to_dict()
    start = (old.assign(s=old["minutes"] >= 60).groupby("position")["s"].mean()).to_dict()
    mins_app = apps.groupby("position")["minutes"].mean().to_dict()   # minutes per appearance
    oldt = tf[tf["season"].isin(PRIOR_SEASONS)]
    league_gf = float(pd.concat([oldt["FTHG"], oldt["FTAG"]]).mean())
    league_sot = float(pd.concat([oldt["HST"], oldt["AST"]]).mean())
    # Promoted teams in their first 19 matches back (2017-18 .. 2021-22).
    tm = team_matches(tf)
    tm = tm[tm["season"].isin(PRIOR_SEASONS[1:])]
    first = tm[tm["spell_new_season"] & (tm["season_match_no"] < 19)]
    return {
        "g90": g90, "start": start, "mins_app": mins_app,
        "league_gf": league_gf, "league_sot": league_sot,
        "promo_gf": float(first["gf"].mean()), "promo_ga": float(first["ga"].mean()),
        "promo_sf": float(first["sf"].mean()), "promo_sa": float(first["sa"].mean()),
    }


# ----------------------------------------------------------------------------
# Team strength state (football-data results)
# ----------------------------------------------------------------------------

def team_matches(tf: pd.DataFrame) -> pd.DataFrame:
    h = pd.DataFrame({"season": tf["season"], "kickoff_time": tf["kickoff_time"], "team": tf["HomeTeam"],
                      "gf": tf["FTHG"], "ga": tf["FTAG"], "sf": tf["HST"], "sa": tf["AST"]})
    a = pd.DataFrame({"season": tf["season"], "kickoff_time": tf["kickoff_time"], "team": tf["AwayTeam"],
                      "gf": tf["FTAG"], "ga": tf["FTHG"], "sf": tf["AST"], "sa": tf["HST"]})
    tm = pd.concat([h, a], ignore_index=True).sort_values(["team", "kickoff_time"]).reset_index(drop=True)
    seasons = sorted(tf["season"].unique())
    sidx = {s: i for i, s in enumerate(seasons)}
    tm["s_i"] = tm["season"].map(sidx)
    prev_s = tm.groupby("team")["s_i"].shift()
    # A new spell starts when the team was absent the previous season (promoted back).
    tm["spell_start"] = prev_s.isna() | (tm["s_i"] - prev_s > 1)
    tm["spell"] = tm.groupby("team")["spell_start"].cumsum()
    tm["season_match_no"] = tm.groupby(["team", "season"]).cumcount()
    first_season_of_spell = tm.groupby(["team", "spell"])["s_i"].transform("min")
    tm["spell_new_season"] = (tm["s_i"] == first_season_of_spell) & (tm["s_i"] > 0)
    return tm


def team_state(tf: pd.DataFrame, pr: dict) -> pd.DataFrame:
    """State of each team *after* each of its matches: shrunk EW means."""
    tm = team_matches(tf)
    decay = 0.5 ** (1.0 / TEAM_HALFLIFE)
    out = []
    for (team, spell), g in tm.groupby(["team", "spell"], sort=False):
        promoted = bool(g["spell_new_season"].iloc[0])
        prior = ({"gf": pr["promo_gf"], "ga": pr["promo_ga"], "sf": pr["promo_sf"], "sa": pr["promo_sa"]}
                 if promoted else
                 {"gf": pr["league_gf"], "ga": pr["league_gf"], "sf": pr["league_sot"], "sa": pr["league_sot"]})
        w = {k: 0.0 for k in prior}
        acc = {k: 0.0 for k in prior}
        rows = []
        for r in g.itertuples(index=False):
            for k in acc:
                value = getattr(r, k)
                if np.isnan(value):  # shots not published yet: leave that average as it was
                    continue
                w[k] = w[k] * decay + 1.0
                acc[k] = acc[k] * decay + value
            rows.append({f"t_{k}": (acc[k] + K_TEAM * prior[k]) / (w[k] + K_TEAM) for k in acc})
        st = pd.DataFrame(rows, index=g.index)
        st["team"] = team
        st["state_kickoff"] = g["kickoff_time"]
        out.append(st)
    return pd.concat(out).sort_values("state_kickoff").reset_index(drop=True)


def team_prior_state(pr: dict, promoted: bool) -> dict:
    if promoted:
        return {"t_gf": pr["promo_gf"], "t_ga": pr["promo_ga"], "t_sf": pr["promo_sf"], "t_sa": pr["promo_sa"]}
    return {"t_gf": pr["league_gf"], "t_ga": pr["league_gf"], "t_sf": pr["league_sot"], "t_sa": pr["league_sot"]}


# ----------------------------------------------------------------------------
# Player state
# ----------------------------------------------------------------------------

def player_states(pf: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Three state tables, each = player's state *after* a given row, keyed by kickoff."""
    pf = pf.sort_values(["code", "kickoff_time", "fixture"]).reset_index(drop=True)
    g = pf.groupby("code", sort=False)

    # 1) squad rows (incl. 0-minute rows): start rate, minutes
    start = pf["starts"].where(pf["starts"].notna(), (pf["minutes"] >= 60).astype(float))
    rows = pf[["code", "kickoff_time"]].copy()
    rows["r_n"] = g.cumcount().add(1).clip(upper=N_ROWS)
    rows["r_starts"] = start.groupby(pf["code"]).rolling(N_ROWS, min_periods=1).sum().values
    rows["r_mins"] = pf["minutes"].groupby(pf["code"]).rolling(N_ROWS, min_periods=1).mean().values
    rows["r_mins_short"] = pf["minutes"].groupby(pf["code"]).rolling(N_ROWS_SHORT, min_periods=1).mean().values

    # 2) appearances: goals/90, cumulative appearances
    ap = pf[pf["minutes"] > 0].copy()
    ga = ap.groupby("code", sort=False)
    apps = ap[["code", "kickoff_time"]].copy()
    apps["a_goals"] = ga["goals_scored"].rolling(N_APPS_GOALS, min_periods=1).sum().values
    apps["a_mins"] = ga["minutes"].rolling(N_APPS_GOALS, min_periods=1).sum().values
    apps["a_total"] = ga.cumcount().add(1).values
    # minutes per appearance (last 10 apps) and long-run goals (last 38 apps)
    apps["a_mins10"] = ga["minutes"].rolling(N_APPS_MINS, min_periods=1).sum().values
    apps["a_n10"] = ga.cumcount().add(1).clip(upper=N_APPS_MINS).values
    apps["a_goals38"] = ga["goals_scored"].rolling(N_APPS_LONG, min_periods=1).sum().values
    apps["a_mins38"] = ga["minutes"].rolling(N_APPS_LONG, min_periods=1).sum().values

    # 3) appearances with real xG (2022-23 GW1-15 are NA -> never treated as xG observations)
    ax = ap[ap["expected_goals"].notna()]
    gx = ax.groupby("code", sort=False)
    xg = ax[["code", "kickoff_time"]].copy()
    xg["x_xg"] = gx["expected_goals"].rolling(N_APPS_XG, min_periods=1).sum().values
    xg["x_mins"] = gx["minutes"].rolling(N_APPS_XG, min_periods=1).sum().values
    xg["x_xg38"] = gx["expected_goals"].rolling(N_APPS_LONG, min_periods=1).sum().values
    xg["x_mins38"] = gx["minutes"].rolling(N_APPS_LONG, min_periods=1).sum().values

    out = {}
    for name, t in {"rows": rows, "apps": apps, "xg": xg}.items():
        t = t.rename(columns={"kickoff_time": f"{name}_kickoff"})
        out[name] = t.sort_values(f"{name}_kickoff").reset_index(drop=True)
    return out


# ----------------------------------------------------------------------------
# Targets and assembly
# ----------------------------------------------------------------------------

def make_targets(pf: pd.DataFrame, dl: pd.DataFrame, seasons=TARGET_SEASONS, horizons=HORIZONS) -> pd.DataFrame:
    t = pf[pf["season"].isin(seasons) & pf["position"].isin(["MID", "FWD"])]
    t = t[["code", "name", "season", "fixture", "round", "kickoff_time", "was_home", "position",
           "team", "opp", "minutes", "goals_scored", "starts"]].copy()
    t = t.merge(dl[["season", "round", "gw_idx"]], on=["season", "round"], how="left")
    season_start = dl[dl["gw_idx"] == 0].set_index("season")["deadline"]
    out = []
    for h in horizons:
        x = t.copy()
        x["horizon"] = h
        x["issue_idx"] = x["gw_idx"] - (h - 1)
        x = x[x["issue_idx"] >= 0]
        x = x.merge(dl[["season", "gw_idx", "round", "deadline"]].rename(
            columns={"gw_idx": "issue_idx", "round": "issue_round"}), on=["season", "issue_idx"], how="left")
        out.append(x)
    t = pd.concat(out, ignore_index=True)
    t["season_start"] = t["season"].map(season_start)
    return t


def assemble(targets: pd.DataFrame, states: dict, tstate: pd.DataFrame, pr: dict,
             promoted_by_season: dict) -> pd.DataFrame:
    t = targets.sort_values("deadline").reset_index(drop=True)
    for name, st in states.items():
        t = pd.merge_asof(t, st, left_on="deadline", right_on=f"{name}_kickoff", by="code",
                          allow_exact_matches=False, direction="backward")
    # newcomer: no appearance strictly before the season's first deadline
    nc = pd.merge_asof(t[["season_start", "code"]].reset_index().sort_values("season_start"),
                       states["apps"][["code", "apps_kickoff", "a_total"]],
                       left_on="season_start", right_on="apps_kickoff", by="code",
                       allow_exact_matches=False, direction="backward").set_index("index").sort_index()
    t["newcomer"] = nc["a_total"].isna().astype(int)
    t["season_start_kickoff_used"] = nc["apps_kickoff"]

    promo_pairs = {(s, team) for s, teams in promoted_by_season.items() for team in teams}
    for side in ("team", "opp"):
        ts = tstate.rename(columns={c: f"{side}_{c}" for c in ["t_gf", "t_ga", "t_sf", "t_sa", "state_kickoff"]})
        ts = ts.rename(columns={"team": side})
        t = pd.merge_asof(t, ts, left_on="deadline", right_on=f"{side}_state_kickoff", by=side,
                          allow_exact_matches=False, direction="backward")
        is_promo = np.array([(s, x) in promo_pairs for s, x in zip(t["season"], t[side])])
        # A promoted team's state from before this season belongs to an earlier spell -> discard.
        stale = (is_promo & (t[f"{side}_state_kickoff"] < t["season_start"])).to_numpy()
        invalid = stale | t[f"{side}_state_kickoff"].isna().to_numpy()
        for k in ["t_gf", "t_ga", "t_sf", "t_sa"]:
            fill = np.where(is_promo, team_prior_state(pr, True)[k], team_prior_state(pr, False)[k])
            t[f"{side}_{k}"] = np.where(invalid, fill, t[f"{side}_{k}"])
        t.loc[invalid, f"{side}_state_kickoff"] = pd.NaT
    return finish(t, pr)


def finish(t: pd.DataFrame, pr: dict) -> pd.DataFrame:
    pos = t["position"]
    g90p = pos.map(pr["g90"])
    stp = pos.map(pr["start"])
    xg_sum = t["x_xg"].fillna(0.0)
    xg_min = t["x_mins"].fillna(0.0)
    t["xg90"] = (xg_sum + K_XG * g90p) / (xg_min / 90 + K_XG)
    t["goals90"] = (t["a_goals"].fillna(0) + K_GOALS * g90p) / (t["a_mins"].fillna(0) / 90 + K_GOALS)
    t["start_rate"] = (t["r_starts"].fillna(0) + K_START * stp) / (t["r_n"].fillna(0) + K_START)
    t["mins_avg"] = t["r_mins"].fillna(0) / 90
    t["mins_trend"] = (t["r_mins_short"].fillna(0) - t["r_mins"].fillna(0)) / 90
    t["team_att"] = np.log(t["team_t_gf"] / pr["league_gf"])
    t["team_att_sot"] = np.log(t["team_t_sf"] / pr["league_sot"])
    t["opp_def"] = np.log(t["opp_t_ga"] / pr["league_gf"])
    t["opp_def_sot"] = np.log(t["opp_t_sa"] / pr["league_sot"])
    t["home"] = t["was_home"].astype(int)
    t["is_fwd"] = (pos == "FWD").astype(int)
    t["prior_apps"] = t["a_total"].fillna(0).astype(int)
    t["log_apps"] = np.log1p(t["prior_apps"])
    for c in ["x_xg38", "x_mins38", "a_goals38", "a_mins38", "a_mins10", "a_n10"]:
        t[c] = t[c].fillna(0.0)
    t["g90_prior"] = g90p
    t["exp_mins"] = (t["a_mins10"] + K_MINS * pos.map(pr["mins_app"])) / (t["a_n10"] + K_MINS)
    t["log_exp_mins"] = np.log(t["exp_mins"] / 90)
    t["log_xg_match"] = np.log(t["xg90"]) + t["log_exp_mins"] + t["team_att"] + t["opp_def"]
    add_long(t, K_LONG)
    # labels / slices (ex post: never features)
    t["appeared"] = t["minutes"] > 0
    t["y"] = (t["goals_scored"] > 0).astype(int)
    t["started"] = t["starts"]
    t["split"] = split_of(t["season"], t["round"])
    keep = (["code", "name", "season", "fixture", "round", "kickoff_time", "horizon", "issue_round",
             "deadline", "position", "team", "opp", "split"]
            + FEATURE_COLS + MATCH_COLS + LONG_RAW_COLS
            + ["prior_apps", "appeared", "y", "minutes", "started"]
            + ["rows_kickoff", "apps_kickoff", "xg_kickoff", "team_state_kickoff", "opp_state_kickoff",
               "season_start_kickoff_used"])
    return t[keep].sort_values(["season", "kickoff_time", "code", "horizon"]).reset_index(drop=True)


def add_long(t: pd.DataFrame, k: float) -> pd.DataFrame:
    """Long-run rates (last 38 apps) shrunk with k pseudo-90s of the position prior; in place."""
    t["xg90_long"] = (t["x_xg38"] + k * t["g90_prior"]) / (t["x_mins38"] / 90 + k)
    t["goals90_long"] = (t["a_goals38"] + k * t["g90_prior"]) / (t["a_mins38"] / 90 + k)
    t["log_xg_match_long"] = np.log(t["xg90_long"]) + t["log_exp_mins"] + t["team_att"] + t["opp_def"]
    return t


def promoted_by_season(tf: pd.DataFrame) -> dict:
    seasons = sorted(tf["season"].unique())
    teams = {s: set(tf.loc[tf["season"] == s, "HomeTeam"]) for s in seasons}
    return {s: teams[s] - teams[seasons[i - 1]] for i, s in enumerate(seasons) if i > 0}


def build(pf: pd.DataFrame | None = None, tf: pd.DataFrame | None = None,
          seasons=TARGET_SEASONS) -> pd.DataFrame:
    if pf is None or tf is None:
        pf, tf = load_inputs()
    pr = priors(pf, tf)
    dl = deadlines(pf)
    targets = make_targets(pf, dl, seasons)
    states = player_states(pf)
    tstate = team_state(tf, pr)
    return assemble(targets, states, tstate, pr, promoted_by_season(tf))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=FEATURES_PATH)
    a = ap.parse_args()
    f = build()
    f.to_parquet(a.out, index=False)
    app = f[f["appeared"]]
    print(f"wrote {a.out} rows={len(f):,} (appeared={len(app):,})")
    print(app.groupby(["split", "horizon"]).agg(n=("y", "size"), rate=("y", "mean")).to_string())


if __name__ == "__main__":
    main()
