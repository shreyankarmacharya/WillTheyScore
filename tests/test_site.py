"""Team news on the website: what each label may claim about one match."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("export_data", ROOT / "site" / "scripts" / "export_data.py")
site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(site)

SATURDAY, TUESDAY = "2027-01-02T15:00:00Z", "2027-01-05T19:45:00Z"


def player(status, news, chance=None):
    return {"status": status, "news": news, "news_added": "2026-12-28T10:00:00Z",
            "chance_of_playing_next_round": chance}


def test_departed_players_are_departed_in_every_gameweek():
    for p in (player("u", "Has joined Juventus permanently", 0),
              player("n", "Has joined Hull City on loan for the rest of the season")):
        for is_next in (True, False):
            assert site.match_news(p, is_next, SATURDAY, [SATURDAY])["availability"] == "departed"


def test_only_a_ban_drops_if_they_play():
    ban = site.match_news(player("s", "Suspended until 1 Jan", 0), False, SATURDAY, [SATURDAY])
    knock = site.match_news(player("i", "Knee injury - Expected back 1 Jan", 0), False, SATURDAY, [SATURDAY])
    assert ban["dueBack"] and not knock["dueBack"]
    assert ban["availability"] == knock["availability"] == "unconfirmed"


def test_double_gameweek_ban_ending_between_the_matches():
    p = player("s", "Suspended until 4 Jan", 0)
    first = site.match_news(p, True, SATURDAY, [SATURDAY, TUESDAY])
    second = site.match_news(p, True, TUESDAY, [SATURDAY, TUESDAY])
    assert first["availability"] == "out"
    assert second["availability"] == "unconfirmed" and second["dueBack"]
    # In an ordinary gameweek FPL's own figure stands.
    assert site.match_news(p, True, TUESDAY, [TUESDAY])["availability"] == "out"


def test_blank_gameweek_gets_a_row_and_sorts_last():
    featured = {"full_name": "A Player", "position": "MID"}
    teams = {1: {"name": "Home FC"}}
    fixtures = {9: {"event": 20, "team_h": 2, "team_a": 3}}
    row = site.without_forecast(featured, {"team": 1}, 20, teams, fixtures)
    assert row["availability"] == "no_match" and row["probability"] is None
    ranked = [{"availability": "available", "probability": 0.01, "name": "B"}, row]
    assert sorted(ranked, key=site.week_order)[-1] is row
