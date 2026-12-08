"""Results enter the forecast fixture by fixture, and scores do not wait for football-data."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import audit_football_data as FD  # noqa: E402
import features as F  # noqa: E402
import live_forecast as LF  # noqa: E402


def fixture(i, gw, finished=True, home=1, away=2):
    return {"id": i, "event": gw, "finished": finished, "team_h": home, "team_a": away,
            "team_h_score": 1, "team_a_score": 0}


def test_data_through_counts_finished_fixtures_in_a_gameweek_still_running():
    fixtures = [fixture(1, 1), fixture(2, 1), fixture(3, 2), fixture(4, 2, finished=False)]
    used = LF.finished_fixture_ids(fixtures)
    assert used == {1, 2, 3}
    assert LF.data_through(fixtures, used) == (1, 1)


def test_player_rows_must_add_up_to_the_score():
    rows = pd.DataFrame({"was_home": [True] * 11 + [False] * 11, "minutes": [90] * 22,
                         "goals_scored": [1] + [0] * 21, "own_goals": [0] * 22})
    assert LF.adds_up(rows, fixture(1, 1))
    assert not LF.adds_up(rows.assign(goals_scored=0), fixture(1, 1))
    assert not LF.adds_up(rows.iloc[:3], fixture(1, 1))


def test_cached_player_data_is_refetched_after_a_new_or_checked_fixture():
    need = [fixture(1, 1), fixture(2, 2, home=3, away=4)]
    assert LF.cache_state(1, need[:1], set()) != LF.cache_state(1, need[:1], {1})
    assert LF.cache_state(1, need[:1], set()) == LF.cache_state(1, need, set())  # another team's match


def test_score_without_shots_updates_goals_only():
    tf = pd.DataFrame({
        "season": ["2026-27"] * 2, "kickoff_time": pd.to_datetime(["2026-08-15", "2026-08-22"], utc=True),
        "HomeTeam": ["A", "A"], "AwayTeam": ["B", "B"], "FTHG": [1, 5], "FTAG": [1, 0],
        "HST": [4.0, np.nan], "AST": [4.0, np.nan],
    })
    prior = {k: 1.0 for k in ("league_gf", "league_sot", "promo_gf", "promo_ga", "promo_sf", "promo_sa")}
    state = F.team_state(tf, prior)
    first, second = state[state["team"] == "A"].to_dict("records")
    assert second["t_gf"] > first["t_gf"]
    assert second["t_sf"] == first["t_sf"]


def test_fpl_scores_fill_only_the_live_season():
    fpl = pd.DataFrame({"season": ["2025-26", "2026-27", "2026-27"], "fixture": [7, 7, 8],
                        "kickoff_time": pd.to_datetime(["2025-09-01", "2026-09-01", "2026-09-02"], utc=True),
                        "home_id": [1, 1, 2], "away_id": [2, 2, 1], "h": [1, 2, 3], "a": [0, 0, 0],
                        "HomeTeam": ["A", "A", "B"], "AwayTeam": ["B", "B", "A"]})
    joined = pd.DataFrame({"season": ["2026-27"], "fixture": [7]})
    extra = FD.scores_from_fpl(fpl, joined)
    assert list(extra["fixture"]) == [8] and list(extra["FTHG"]) == [3]
