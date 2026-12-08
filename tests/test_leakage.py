"""Leakage tests for scripts/features.py.

Run:  .venv/bin/python -m pytest tests/ -q

1. Provenance: every history row used by a feature kicked off strictly before
   the issue deadline, and every target kicks off at or after it.
2. Future perturbation: scramble every outcome at/after a deadline D (player
   minutes/goals/xG/starts and team scores/shots). Features of every row issued
   at or before D must be bit-for-bit unchanged.
3. Canary: a deliberately leaky builder (as-of = target kickoff) must FAIL check
   2, so the test can actually detect leakage.
4. Brute force: recompute features for random rows with plain filtering on
   kickoff < deadline and compare with the vectorised builder.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import features as F  # noqa: E402

CHECK_COLS = F.FEATURE_COLS + F.MATCH_COLS + F.LONG_RAW_COLS + ["prior_apps"]
KEY = ["code", "fixture", "season", "horizon"]


@pytest.fixture(scope="module")
def inputs():
    return F.load_inputs()


@pytest.fixture(scope="module")
def base(inputs):
    pf, tf = inputs
    return F.build(pf.copy(), tf.copy())


def _build_parts(pf, tf, leaky=False):
    pr = F.priors(pf, tf)
    dl = F.deadlines(pf)
    targets = F.make_targets(pf, dl)
    if leaky:  # sees everything up to and including the target match
        targets = targets.assign(true_deadline=targets["deadline"],
                                 deadline=targets["kickoff_time"] + pd.Timedelta(seconds=1))
    out = F.assemble(targets, F.player_states(pf), F.team_state(tf, pr), pr, F.promoted_by_season(tf))
    return out


def _perturb(pf, tf, cutoff, seed):
    rng = np.random.default_rng(seed)
    pf, tf = pf.copy(), tf.copy()
    m = (pf["kickoff_time"] >= cutoff).to_numpy()
    n = int(m.sum())
    pf.loc[m, "minutes"] = rng.integers(0, 91, n)
    pf.loc[m, "goals_scored"] = rng.integers(0, 4, n)
    pf.loc[m, "starts"] = rng.integers(0, 2, n).astype(float)
    pf.loc[m, "expected_goals"] = rng.uniform(0, 2, n)
    mt = (tf["kickoff_time"] >= cutoff).to_numpy()
    k = int(mt.sum())
    for c in ["FTHG", "FTAG", "HST", "AST"]:
        tf.loc[mt, c] = rng.integers(0, 9, k)
    return pf, tf


def test_provenance(base):
    assert (base["kickoff_time"] >= base["deadline"]).all(), "a target kicks off before its deadline"
    for c in ["rows_kickoff", "apps_kickoff", "xg_kickoff", "team_state_kickoff", "opp_state_kickoff",
              "season_start_kickoff_used"]:
        used = base[c].notna()
        bad = base.loc[used, c] >= base.loc[used, "deadline"]
        assert not bad.any(), f"{c}: {int(bad.sum())} rows use data from at/after the deadline"
    assert base[F.FEATURE_COLS + F.MATCH_COLS].notna().all().all()
    assert np.isfinite(base[F.MATCH_COLS].to_numpy()).all()


# One deadline per split, mid-season, plus a season opener (cross-season lookback).
CUTOFFS = ["2023-02-04", "2024-01-13", "2024-08-16", "2025-03-08", "2026-02-07", "2026-10-03"]


@pytest.mark.parametrize("day", CUTOFFS)
def test_future_perturbation(inputs, base, day):
    pf, tf = inputs
    dls = base["deadline"].drop_duplicates().sort_values()
    D = dls[dls >= pd.Timestamp(day, tz="UTC")].iloc[0]
    pf2, tf2 = _perturb(pf, tf, D, seed=hash(day) % 2**32)
    pert = F.build(pf2, tf2)
    a = base[base["deadline"] <= D].set_index(KEY).sort_index()
    b = pert[pert["deadline"] <= D].set_index(KEY).sort_index()
    assert a.index.equals(b.index)
    assert (a["deadline"] == D).sum() > 0
    pd.testing.assert_frame_equal(a[CHECK_COLS], b[CHECK_COLS], check_exact=True)


def test_canary_detects_leak(inputs):
    pf, tf = inputs
    leak = _build_parts(pf.copy(), tf.copy(), leaky=True)
    dls = leak["deadline"]
    D = pd.Timestamp("2024-01-13", tz="UTC")
    pf2, tf2 = _perturb(pf, tf, D, seed=7)
    leak2 = _build_parts(pf2, tf2, leaky=True)
    # rows whose *true* deadline is <= D, but whose leaky as-of time is after D
    sel = lambda f: f.set_index(KEY).sort_index()  # noqa: E731
    a, b = sel(leak), sel(leak2)
    rows = (a["kickoff_time"] >= D) & (a["kickoff_time"] < D + pd.Timedelta(days=7))
    assert rows.sum() > 0
    diff = (a.loc[rows, CHECK_COLS] != b.loc[rows, CHECK_COLS]).any(axis=1)
    assert diff.mean() > 0.5, "perturbation check failed to flag a known-leaky builder"


def test_brute_force_sample(inputs, base):
    pf, tf = inputs
    pr = F.priors(pf, tf)
    rng = np.random.default_rng(0)
    sample = base.iloc[rng.choice(len(base), 300, replace=False)]
    for r in sample.itertuples(index=False):
        h = pf[(pf["code"] == r.code) & (pf["kickoff_time"] < r.deadline)].sort_values(["kickoff_time", "fixture"])
        apps = h[h["minutes"] > 0]
        p = pr["g90"][r.position]
        last = apps.tail(F.N_APPS_GOALS)
        g90 = (last["goals_scored"].sum() + F.K_GOALS * p) / (last["minutes"].sum() / 90 + F.K_GOALS)
        xa = apps[apps["expected_goals"].notna()].tail(F.N_APPS_XG)
        xg90 = (xa["expected_goals"].sum() + F.K_XG * p) / (xa["minutes"].sum() / 90 + F.K_XG)
        rows = h.tail(F.N_ROWS)
        st = rows["starts"].where(rows["starts"].notna(), (rows["minutes"] >= 60).astype(float))
        sr = (st.sum() + F.K_START * pr["start"][r.position]) / (len(rows) + F.K_START)
        # expected minutes per appearance (last 10 apps) and long-run rates (last 38 apps)
        a10 = apps.tail(F.N_APPS_MINS)
        em = (a10["minutes"].sum() + F.K_MINS * pr["mins_app"][r.position]) / (len(a10) + F.K_MINS)
        a38 = apps.tail(F.N_APPS_LONG)
        gl = (a38["goals_scored"].sum() + F.K_LONG * p) / (a38["minutes"].sum() / 90 + F.K_LONG)
        x38 = apps[apps["expected_goals"].notna()].tail(F.N_APPS_LONG)
        xl = (x38["expected_goals"].sum() + F.K_LONG * p) / (x38["minutes"].sum() / 90 + F.K_LONG)
        assert np.isclose(r.exp_mins, em), (r.code, r.deadline)
        assert np.isclose(r.goals90_long, gl), (r.code, r.deadline)
        assert np.isclose(r.xg90_long, xl), (r.code, r.deadline)
        lam = xg90 * em / 90 * np.exp(r.team_att + r.opp_def)
        assert np.isclose(r.log_xg_match, np.log(lam)), (r.code, r.deadline)
        assert r.prior_apps == len(apps)
        assert np.isclose(r.goals90, g90), (r.code, r.deadline)
        assert np.isclose(r.xg90, xg90), (r.code, r.deadline)
        assert np.isclose(r.start_rate, sr), (r.code, r.deadline)
