"""Compact, versioned context for the append-only archive. No raw API responses here."""
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import csv
import json
import re

ROOT = Path(__file__).resolve().parents[1]
SEASON = "2026-27"
FIRST_LIVE_GW = 13
COHORT = "featured20-20261205"
PUBLICATION = ROOT / "forecasts/publication" / SEASON
ISSUES = PUBLICATION / "issues.jsonl"
FEATURED = ROOT / "data/featured/featured20.csv"
ADDITIONS = ROOT / "data/featured/additions.csv"
SCHEMA = 1


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def site_players():
    """Keep later additions separate from the original page-view ranking."""
    players = read_csv(FEATURED) + read_csv(ADDITIONS)
    if len({p["code"] for p in players}) != len(players):
        raise ValueError("Duplicate player code on the forecast board")
    return players


def utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_season(bootstrap):
    first = min(bootstrap["events"], key=lambda event: event["id"])
    if first["id"] != 1 or first["deadline_time"][:4] != SEASON[:4]:
        raise ValueError("FPL season differs from the publication season")


def observation(bootstrap, at):
    """Retain only featured availability flags. Keep news text out of the repository."""
    check_season(bootstrap)
    codes = {int(p["code"]) for p in site_players()}
    flags = {}
    for p in bootstrap["elements"]:
        if p["code"] not in codes:
            continue
        news = p.get("news") or ""
        condition = re.search(r"^[A-Za-z -]{1,28}(?:injury|illness|knock)\b", news, re.I)
        back = re.search(r"(Expected back|Suspended until) (\d{1,2} [A-Z][a-z]{2})", news)
        flags[str(p["code"])] = {
            "condition": condition[0] if condition else None,
            "returnDate": back[2] if back else None, "suspended": p["status"] == "s",
            "departed": bool(re.search(r"has (?:joined .*(?:permanently|for the rest of the sea)|departed)", news, re.I)),
            "team": p["team"], "status": p["status"], "news_added": p["news_added"],
            "chance_of_playing_next_round": p["chance_of_playing_next_round"],
        }
    return {"observedAt": at, "source": "FPL", "players": flags,
            "next": next((e["id"] for e in bootstrap["events"] if e["is_next"]), None)}


def issue_record(run, rows, bootstrap, fixtures, *, observed_at, exact=True, revision=None):
    """The archive supplies element, code, fixture, lead and probabilities. Freeze the join here."""
    check_season(bootstrap)
    players = {p["id"]: p for p in bootstrap["elements"]}
    fixtures = {f["id"]: f for f in fixtures}
    teams = {t["id"]: t["name"] for t in bootstrap["teams"]}
    deadlines = {e["id"]: e["deadline_time"] for e in bootstrap["events"]}
    if deadlines[run["next_gw"]] != run["deadline"] or len(rows) != run["rows"]:
        raise ValueError("Issue cutoff or size mismatch")
    matches = {}
    roles = defaultdict(dict)
    for row in rows:
        player = players[int(row["element"])]
        fixture = fixtures[int(row["fixture"])]
        gw = int(row["gw"])
        home, away = fixture["team_h"], fixture["team_a"]
        if (player["code"] != int(row["code"]) or player["team"] not in (home, away)
                or fixture["event"] != gw or player["element_type"] not in (3, 4)
                or gw != run["next_gw"] + int(row["horizon"]) - 1):
            raise ValueError("Incompatible player or fixture snapshot")
        role = "MID" if player["element_type"] == 3 else "FWD"
        roles[f'{player["team"]}-{role}'][str(player["id"])] = player["code"]
        matches[str(fixture["id"])] = {"gw": gw, "home": home, "away": away,
                                       "kickoff": fixture["kickoff_time"]}
    through = run.get("data_through_gw", run.get("latest_finished_gw", 0))
    return {
        "schema": SCHEMA, "season": SEASON, "cohort": COHORT,
        "issuedAt": run["run_at"], "completedAt": run.get("completed_at"),
        "next": run["next_gw"], "cutoff": run["deadline"], "version": run["model_version"],
        "rows": len(rows), "revision": revision, "snapshotAt": observed_at, "exact": exact,
        "inputs": {name: f["sha256"] for name, f in run["inputs"].items()},
        "coverage": {"throughGw": through, "extraMatches": run.get("data_extra_matches", 0),
                     "missingGws": list(range(through + 1, run["next_gw"])),
                     "shotsMissingGws": run.get("shots_missing_gws", [])},
        "deadlines": {str(gw): deadlines[gw] for gw in run["gws"]},
        "teams": {str(key): value for key, value in teams.items()},
        "roles": roles, "fixtures": matches,
        "observation": observation(bootstrap, observed_at) if exact else None,
    }


def write_issue(record):
    ISSUES.parent.mkdir(parents=True, exist_ok=True)
    with ISSUES.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n")


def load_issues():
    with ISSUES.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source]


def checked_outcomes(bootstrap, fixtures, gw, payload, forecast_keys, at, digest, previous=None):
    """Validate seasonal identities and explicit minutes. Absence of a row means unresolved."""
    check_season(bootstrap)
    event = next(e for e in bootstrap["events"] if e["id"] == gw)
    if not (event["finished"] and event["data_checked"] and at >= event["deadline_time"]):
        raise ValueError(f"GW{gw} has not been checked")
    ids = {p["id"]: p["code"] for p in bootstrap["elements"]}
    played = {f["id"] for f in fixtures if f["event"] == gw and f["finished"]}
    matches = {}
    for player in payload["elements"]:
        element = player["id"]
        for match in player["explain"]:
            fixture = match["fixture"]
            key = (gw, element, fixture)
            code = forecast_keys.get(key)
            if code is None or fixture not in played:
                continue
            if ids.get(element) != code:
                raise ValueError(f"Player code mismatch for {key}")
            stats = {i["identifier"]: i["value"] for i in match["stats"]}
            minutes, goals = stats.get("minutes"), stats.get("goals_scored", 0)
            if minutes is None:
                continue
            if not isinstance(minutes, int) or minutes < 0 or goals < 0 or (goals and not minutes):
                raise ValueError(f"Invalid stats for {key}")
            pair = f"{element}-{fixture}"
            if pair in matches:
                raise ValueError(f"Duplicate result for {key}")
            matches[pair] = [code, minutes, int(goals > 0)]
    if not matches:
        raise ValueError(f"No matching results for GW{gw}")
    changes = []
    if previous:
        if previous["season"] != SEASON or previous["gw"] != gw:
            raise ValueError("Wrong result season or gameweek")
        if previous["matches"] == matches:
            return previous
        if previous["matches"].keys() - matches.keys() or at <= previous["checkedAt"]:
            raise ValueError(f"Refusing an incomplete or older replacement for GW{gw}")
        changes = previous["changes"] + [{"at": at, "source": previous["sha256"],
            "before": {k: previous["matches"].get(k) for k, v in matches.items()
                       if v != previous["matches"].get(k)}}]
    return {"schema": SCHEMA, "season": SEASON, "gw": gw, "checkedAt": at,
            "source": "FPL event live", "sha256": digest, "matches": matches, "changes": changes}
