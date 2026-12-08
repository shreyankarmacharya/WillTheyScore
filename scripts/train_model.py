#!/usr/bin/env python3
"""Train the live model from scratch and check it matches the saved one.

    .venv/bin/python scripts/train_model.py

Needs data/processed/ (see the README). Both parts are trained on 2022-23 GW16 to
2025-26. While the agent trains, the base probabilities for each season come from a
base model fitted without that season, so the agent never learns from forecasts
that had already seen the results.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import features as F  # noqa: E402
import rl  # noqa: E402
from live_card import FIT_SPLITS, LiveCard, Refuse  # noqa: E402
from models import BaseModel  # noqa: E402


def out_of_fold(rows: pd.DataFrame, pool: pd.DataFrame, k_long: float) -> pd.Series:
    """p_base for every next-gameweek appearance in `pool`, from a model fitted without its season."""
    p = pd.Series(np.nan, index=pool.index)
    for season in sorted(rows["season"].unique()):
        m = BaseModel(k_long).fit(rows[(rows["season"] != season) & (rows["horizon"] == 1)])
        sel = pool["season"] == season
        p[sel] = m.predict(pool[sel])
    return p


def training_env(f: pd.DataFrame, pf: pd.DataFrame, k_long: float) -> rl.Env:
    h1 = f[f["horizon"] == 1]
    apps_h1 = h1[h1["appeared"]]
    fit_rows = f[f["appeared"] & f["split"].isin(FIT_SPLITS)]
    apps = apps_h1[["code", "season", "fixture", "round", "kickoff_time", "y"]].copy()
    apps["pb"] = out_of_fold(fit_rows, apps_h1, k_long)
    xg = pf[["season", "fixture", "code", "expected_goals"]].rename(columns={"expected_goals": "xg"})
    apps = apps.merge(xg, on=["season", "fixture", "code"], how="left")
    slots = h1[h1["split"].isin(FIT_SPLITS)][["code", "season", "round", "deadline", "prior_apps", rl.ROLE]]
    return rl.build_env(apps, slots, sorted(slots["season"].unique()))


def check(card: LiveCard, pf: pd.DataFrame, tf: pd.DataFrame) -> None:
    """Raise Refuse unless training from scratch reproduces the saved model."""
    f = F.build(pf, tf, seasons=F.TARGET_SEASONS[:-1])
    card.verify_base(f)
    c = card.rl
    env = training_env(f, pf, card.d["base"]["k_long"])
    bins = rl.fit_bins(env, c["W"])
    centre = rl.fit_centre(env, c["W"], bins)
    Q = rl.train_q(env, c["W"], bins, c["gamma"], c["seed"], centre=centre)
    if not np.allclose(np.array(centre.c), np.array(card.centre.c), rtol=0, atol=1e-12):
        raise Refuse("retrained centring constants differ from the saved model")
    if not np.allclose(Q, card.Q, rtol=1e-5, atol=1e-9):
        raise Refuse("retrained Q-tables differ from the saved model")


def main() -> int:
    card = LiveCard.load()
    pf, tf = F.load_inputs()
    try:
        check(card, pf, tf)
    except Refuse as e:
        print(f"FAILED: {e}")
        return 1
    print(f"retraining reproduces {card.version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
