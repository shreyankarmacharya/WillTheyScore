"""The forecast archive is append-only.

1. Every byte of forecasts/archive.csv as committed at git HEAD must still be there,
   unchanged, at the start of the working-tree file (rows may only be appended).
2. Schema and internal consistency of every row: columns, issued strictly before the
   deadline, p = sigmoid(logit(p_base) + b), |b| <= 1.5, no duplicate keys.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
ARCHIVE = ROOT / "forecasts" / "archive.csv"
COLS = ["issued_at", "deadline", "gw", "horizon", "code", "element", "fixture",
        "p", "p_base", "b", "model_version"]


def head_bytes(rel: str) -> bytes | None:
    r = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True)
    return r.stdout if r.returncode == 0 else None


def check_prefix(old: bytes | None, new: bytes) -> None:
    if old is None:
        return
    assert new[: len(old)] == old, "forecasts/archive.csv: rows committed at HEAD were edited or removed"


def test_committed_rows_unchanged():
    old = head_bytes("forecasts/archive.csv")
    if old is None:
        pytest.skip("archive.csv not committed yet")
    assert ARCHIVE.exists(), "archive.csv was deleted"
    check_prefix(old, ARCHIVE.read_bytes())


def test_prefix_check_catches_edits():
    old = b"issued_at,p\n2026-01-01T00:00:00Z,0.1\n"
    check_prefix(old, old + b"2026-01-02T00:00:00Z,0.2\n")  # append: fine
    with pytest.raises(AssertionError):
        check_prefix(old, b"issued_at,p\n2026-01-01T00:00:00Z,0.2\n")  # edit
    with pytest.raises(AssertionError):
        check_prefix(old, b"issued_at,p\n")  # deletion


def test_schema_and_consistency():
    if not ARCHIVE.exists():
        pytest.skip("no archive yet")
    a = pd.read_csv(ARCHIVE)
    assert list(a.columns) == COLS
    issued = pd.to_datetime(a["issued_at"], utc=True)
    deadline = pd.to_datetime(a["deadline"], utc=True)
    assert (issued < deadline).all(), "a forecast was issued at/after its deadline"
    assert a["horizon"].between(1, 3).all()
    assert ((a["p"] > 0) & (a["p"] < 1)).all() and ((a["p_base"] > 0) & (a["p_base"] < 1)).all()
    assert (a["b"].abs() <= 1.5 + 1e-9).all()
    logit = np.log(a["p_base"] / (1 - a["p_base"]))
    assert np.allclose(1 / (1 + np.exp(-(logit + a["b"]))), a["p"], atol=2e-6)
    assert not a.duplicated(["issued_at", "horizon", "code", "fixture", "model_version"]).any()
