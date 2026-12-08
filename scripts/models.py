"""The base model: logistic regression on a player's long-run record, playing time and the match."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

import features as F

LOG_COLS = {"xg90_long", "goals90_long"}   # rates enter on the log scale


def design(df: pd.DataFrame, cols) -> np.ndarray:
    X = df[list(cols)].astype(float).copy()
    for c in cols:
        if c in LOG_COLS:
            X[c] = np.log(X[c])
    return X.to_numpy()


class BaseModel:
    """Fit one per horizon. k_long sets how hard the long-run rates are pulled to the position average."""

    def __init__(self, k_long: float):
        self.k_long = k_long

    def _X(self, df):
        return design(F.add_long(df.copy(), self.k_long), F.BASE_COLS)

    def fit(self, df):
        X = self._X(df)
        self.scaler = StandardScaler().fit(X)
        self.lr = LogisticRegression(C=1.0, max_iter=2000).fit(self.scaler.transform(X), df["y"])
        return self

    def predict(self, df):
        return self.lr.predict_proba(self.scaler.transform(self._X(df)))[:, 1]
