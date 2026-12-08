"""Tests for the saved model (needs data/processed, so local only).

1. Training from scratch reproduces the saved model.
2. Forecasting a past deadline works on the data available then, and refuses
   if it is handed results from after the deadline.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import features as F  # noqa: E402
import rl  # noqa: E402
import train_model  # noqa: E402
from live_card import LiveCard, Refuse  # noqa: E402

pytestmark = pytest.mark.skipif(not (F.PROC / "fpl_player_fixture.parquet").exists(),
                                reason="needs data/processed (local only)")


@pytest.fixture(scope="module")
def inputs():
    return F.load_inputs()


def test_training_reproduces_the_saved_model(inputs):
    train_model.check(LiveCard.load(), *inputs)


def test_forecasting_a_past_deadline(inputs):
    pf, tf = inputs
    card = LiveCard.load()
    full = F.build(pf, tf)
    rows = full[(full["season"] == "2026-27") & (full["round"] == 11)]
    deadline = rows.loc[rows["horizon"] == 1, "deadline"].iloc[0]
    live = rows[rows["deadline"] == deadline].copy()
    pf_t, tf_t = pf[pf["kickoff_time"] < deadline], tf[tf["kickoff_time"] < deadline]

    out, info = card.issue(live, F.build(pf_t, tf_t), pf_t)
    assert info["rl_decisions_now"] > 100
    assert ((out["p"] > 0) & (out["p"] < 1)).all()
    assert np.allclose(out["p"], rl.sigmoid(rl.logit(out["p_base"]) + out["b"]))

    with pytest.raises(Refuse):
        card.issue(live, full, pf)   # includes results from after the deadline
