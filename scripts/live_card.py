"""The saved model behind the live forecasts: forecasts/models/<model_version>.json.

It holds the base model's coefficients for each horizon and the agent's Q-tables, so
every machine publishes identical numbers. It is never edited; scripts/train_model.py
checks that training from scratch gives the same thing.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import features as F
import rl
from models import BaseModel, design

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "forecasts" / "models"
# This name is written into every row of forecasts/archive.csv.
LIVE_MODEL_VERSION = "p2c.rl_frozen.v2_long.feat-v2.ev-centred.dq.fit2526"
FIT_SPLITS = ("train", "val", "test")  # every finished season, 2022-23 GW16 to 2025-26


class Refuse(RuntimeError):
    """Raised when forecasting would use incomplete or inconsistent data."""


class BaseLR:
    """One horizon of the base model, rebuilt from the saved coefficients."""

    def __init__(self, h: dict, cols, k_long):
        self.b0 = h["intercept"]
        self.w = np.array(h["coef_std"])
        self.mu = np.array(h["scaler_mean"])
        self.sd = np.array(h["scaler_scale"])
        self.cols = cols
        self.k_long = k_long

    def predict(self, df):
        df = F.add_long(df.copy(), self.k_long)
        z = (design(df, self.cols) - self.mu) / self.sd
        return 1 / (1 + np.exp(-(self.b0 + z @ self.w)))


class LiveCard:
    def __init__(self, d: dict):
        self.d = d
        self.version = d["model_version"]
        b = d["base"]
        self.base = {int(h): BaseLR(v, b["features"], b["k_long"]) for h, v in b["horizons"].items()}
        self.rl = d["rl"]
        self.Q = np.array(self.rl["Q"], float)
        self.bins = rl.Bins.from_dict(self.rl["bins"])
        self.centre = rl.Centre.from_dict(self.rl["centre"])

    @classmethod
    def load(cls, version: str = LIVE_MODEL_VERSION) -> "LiveCard":
        p = MODELS_DIR / f"{version}.json"
        if not p.exists():
            raise Refuse(f"{p.relative_to(ROOT)} is missing")
        return cls(json.loads(p.read_text()))

    def verify_base(self, hist: pd.DataFrame) -> None:
        """Refit the base model on finished seasons (`hist`) and compare the coefficients."""
        tr = hist[hist["appeared"] & hist["split"].isin(FIT_SPLITS)]
        k = self.d["base"]["k_long"]
        for h, v in self.d["base"]["horizons"].items():
            m = BaseModel(k).fit(tr[tr["horizon"] == int(h)])
            if not np.allclose(m.lr.coef_[0], v["coef_std"], rtol=1e-5, atol=1e-6):
                raise Refuse(f"{self.version} h={h}: a refit no longer matches the saved model")

    def p_base(self, rows: pd.DataFrame) -> np.ndarray:
        p = np.full(len(rows), np.nan)
        for h, m in self.base.items():
            sel = (rows["horizon"] == h).to_numpy()
            if sel.any():
                p[sel] = m.predict(rows[sel])
        return p

    def issue(self, live: pd.DataFrame, hist: pd.DataFrame, pf: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
        """p_base, b and p = sigmoid(logit(p_base) + b) for every row of one deadline.

        The agent replays the season so far, then decides at this deadline.
        `hist`: features for every season (a player's recent appearances can be seasons old).
        `pf`: the player-fixture table, for xG per appearance."""
        c = self.rl
        deadline = live["deadline"].iloc[0]
        if (live["deadline"] != deadline).any():
            raise Refuse("live rows span more than one deadline")
        season = live["season"].iloc[0]
        out = live.assign(p_base=self.p_base(live))

        h1 = hist[hist["horizon"] == 1]
        ap = h1[h1["appeared"]]
        apps = ap[["code", "season", "fixture", "round", "kickoff_time", "y"]].copy()
        apps["pb"] = self.base[1].predict(ap)
        xg = pf[["season", "fixture", "code", "expected_goals"]].rename(columns={"expected_goals": "xg"})
        apps = apps.merge(xg, on=["season", "fixture", "code"], how="left")
        if (apps["kickoff_time"] >= deadline).any():
            raise Refuse("RL evidence pool has an appearance at/after the deadline")
        cols = ["code", "season", "round", "deadline", "prior_apps", rl.ROLE]
        past = h1[h1["season"] == season][cols]
        nxt = out[out["horizon"] == 1][cols]
        if len(past) and (past["deadline"].max() >= deadline or nxt["round"].isin(past["round"]).any()):
            raise Refuse("RL replay: a past slot is not before the next deadline")

        env = rl.build_env(apps, pd.concat([past, nxt], ignore_index=True), [season])
        r = rl.simulate(env, c["W"], self.bins, self.Q, centre=self.centre)
        out["b"] = rl.b_for_rows(env, r["b"], out)
        out["p"] = rl.sigmoid(rl.logit(out["p_base"].to_numpy()) + out["b"].to_numpy())

        now_dec = env.d_dl == pd.Timestamp(deadline).value
        acts = r["action"][now_dec]
        b = out["b"].to_numpy()
        info = {"rl_mode": c["mode"], "rl_evidence": c["evidence"], "rl_learner": c["learner"],
                "rl_decisions_total": int(len(env.d_dl)), "rl_decisions_now": int(now_dec.sum()),
                "rl_alpha_share_now": {f"{a:g}": round(float(x), 4) for a, x in
                                       zip(rl.ALPHAS, np.bincount(acts, minlength=len(rl.ALPHAS)) / max(len(acts), 1))},
                "b_mean": round(float(b.mean()), 4), "b_nonzero_share": round(float((np.abs(b) > 1e-9).mean()), 4)}
        return out, info
