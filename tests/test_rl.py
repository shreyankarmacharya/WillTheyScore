"""Tests for the RL agent (scripts/rl.py).

1. Synthetic recovery: in a world where every player's true offset is 0 the agent
   should learn to leave forecasts alone; in a world with large, changing offsets
   and a noiseless signal it should learn to take the biggest step.
2. Leakage (real data): states use earlier matches only, and changing outcomes
   after a cutoff leaves every earlier decision unchanged.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import rl  # noqa: E402

FEATS = ROOT / "data" / "processed" / "features.parquet"


def synthetic(n_players=300, n_gw=30, true_sd=0.0, every=5, noiseless=False, seed=0):
    """Players appear every GW with base p 0.12; outcomes from sigmoid(logit p + b_true).
    b_true ~ N(0, true_sd^2) is redrawn every `every` GWs. In the noiseless world the
    signal equals the true probability."""
    rng = np.random.default_rng(seed)
    t0 = pd.Timestamp("2030-08-01", tz="UTC")
    apps, slots = [], []
    for c in range(n_players):
        b_true = 0.0
        for g in range(n_gw):
            if true_sd and g % every == 0:
                b_true = rng.normal(0, true_sd)
            p_true = rl.sigmoid(rl.logit(0.12) + b_true)
            dl = t0 + pd.Timedelta(days=7 * g)
            y = p_true if noiseless else float(rng.random() < p_true)
            xg = -np.log(1 - p_true) if noiseless else np.nan
            apps.append({"code": c, "season": "2030-31", "fixture": g, "round": g + 1,
                         "kickoff_time": dl + pd.Timedelta(hours=3), "y": y, "xg": xg, "pb": 0.12})
            slots.append({"code": c, "season": "2030-31", "round": g + 1, "deadline": dl,
                          "prior_apps": g, "start_rate": 0.5})
    return rl.build_env(pd.DataFrame(apps), pd.DataFrame(slots), ["2030-31"])


def test_learns_to_leave_noise_alone():
    env = synthetic(true_sd=0.0)
    bins = rl.fit_bins(env, 5)
    Q = rl.train_q(env, 5, bins, gamma=0.9, seed=0)
    r = rl.simulate(env, 5, bins, Q)
    share = np.bincount(r["action"], minlength=len(rl.ALPHAS)) / len(r["action"])
    assert share[0] > 0.8, share


def test_learns_to_follow_a_real_change():
    env = synthetic(true_sd=1.0, every=5, noiseless=True)
    bins = rl.fit_bins(env, 3)
    Q = rl.train_q(env, 3, bins, gamma=0.9, seed=0)
    r = rl.simulate(env, 3, bins, Q)
    surprised = (r["state"] // 9) % 3 != 1
    share = np.bincount(r["action"][surprised], minlength=len(rl.ALPHAS)) / surprised.sum()
    assert share.argmax() == len(rl.ALPHAS) - 1 and share[-1] > 0.5, share


def test_signal_uses_goals_where_xg_missing():
    s = rl.signal([1, 0, 1], [np.nan, 0.5, 0.0])
    assert s[0] == 1.0 and np.isclose(s[1], 0.5 * (1 - np.exp(-0.5))) and s[2] == 0.5


@pytest.fixture(scope="module")
def real():
    if not FEATS.exists():
        pytest.skip("needs data/processed (local only)")
    f = pd.read_parquet(FEATS)
    pf = pd.read_parquet(ROOT / "data" / "processed" / "fpl_player_fixture.parquet",
                         columns=["season", "fixture", "code", "expected_goals"])
    pf["code"] = pf["code"].astype("int64")
    h1 = f[(f["horizon"] == 1) & (f["season"] <= "2024-25")]
    apps = h1[h1["appeared"]][["code", "season", "fixture", "round", "kickoff_time", "y"]].copy()
    apps["pb"] = 0.12 + 0.05 * np.tanh(h1.loc[apps.index, "xg90"].to_numpy())  # any pre-deadline function
    apps = apps.merge(pf.rename(columns={"expected_goals": "xg"}), on=["season", "fixture", "code"], how="left")
    slots = h1[h1["season"] == "2024-25"][["code", "season", "round", "deadline", "prior_apps", "start_rate"]]
    return apps, slots


def test_future_outcomes_do_not_change_past_decisions(real):
    apps, slots = real
    env = rl.build_env(apps, slots, ["2024-25"])
    bins = rl.fit_bins(env, 3)
    Q = np.random.default_rng(0).normal(size=(2, rl.N_STATES, len(rl.ALPHAS)))
    cut = pd.Timestamp("2025-01-10", tz="UTC")
    rng = np.random.default_rng(1)
    apps2 = apps.copy()
    m = apps2["kickoff_time"] >= cut
    apps2.loc[m, "y"] = rng.integers(0, 2, int(m.sum()))
    apps2.loc[m, "xg"] = rng.random(int(m.sum())) * 2
    env2 = rl.build_env(apps2, slots, ["2024-25"])
    before = env.d_dl < cut.value
    assert before.any() and (~before).any()
    r1 = rl.simulate(env, 3, bins, Q)
    r2 = rl.simulate(env2, 3, bins, Q)
    for key in ("state", "action", "b"):
        assert np.array_equal(r1[key][before], r2[key][before]), key
    assert not np.array_equal(r1["b"][~before], r2["b"][~before]), "perturbation had no effect"
    assert set(np.unique((r1["state"] // 3) % 3)) == {0, 1, 2}     # all three roles occur
