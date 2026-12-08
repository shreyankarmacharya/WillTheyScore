"""Export the latest featured forecasts, the live record and the earlier evaluation for the website."""

from collections import defaultdict
import csv
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import re


SITE = Path(__file__).resolve().parents[1]
ROOT = SITE.parent
LIVE_INPUTS = ROOT / "data/raw/live_inputs"
FPL_SNAPSHOTS = ROOT / "data/raw/fpl_snapshots"
OUT_STATUSES = {"i", "s", "u", "n"}
DOUBTFUL_CHANCES = {25, 50, 75}
# The two ways FPL news gives a return date. A ban's end is fixed; an injury date is an estimate
# that FPL often pushes back.
RETURN_DATE = re.compile(r"(?:Expected back|Suspended until) (\d{1,2} [A-Z][a-z]{2})")
SUSPENDED = re.compile(r"Suspended until ")
# News that a player has left the club. FPL's status "u" says the same thing.
DEPARTED = re.compile(r"has (?:joined .*(?:permanently|for the rest of the sea)|departed)", re.IGNORECASE)
# Rows with nothing to rank go last, in this order.
LAST = {"out": 1, "departed": 2, "no_match": 3, "no_forecast": 4}
EVALUATION = ROOT / "evaluation"
OUTPUT = SITE / "src/data/site.json"
EVALUATION_WINDOW = "GW1–13"
RESULTS = LIVE_INPUTS / "results"
# The first gameweek forecast by the current model before its deadline.
FIRST_LIVE_GW = 13


def csv_rows(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def read_gzip(path):
    with gzip.open(path, "rt", encoding="utf-8") as source:
        return json.load(source)


def snapshot_pairs(issued_at):
    with (ROOT / "forecasts/runs.jsonl").open(encoding="utf-8") as source:
        for line in source:
            run = json.loads(line)
            if run["run_at"] == issued_at and run.get("appended"):
                inputs = run["inputs"]
                yield (
                    ROOT / inputs["bootstrap-static"]["path"],
                    ROOT / inputs["fixtures"]["path"],
                )

    fixture_files = LIVE_INPUTS.rglob("*_fixtures.json.gz")
    for fixture_file in sorted(fixture_files, key=lambda file: file.name, reverse=True):
        stamp = fixture_file.name.split("_", 1)[0]
        yield fixture_file.with_name(f"{stamp}_bootstrap-static.json.gz"), fixture_file


def local_fixture_data(issued_at, forecasts):
    for bootstrap_file, fixture_file in snapshot_pairs(issued_at):
        if not (bootstrap_file.is_file() and fixture_file.is_file()):
            continue
        bootstrap = read_gzip(bootstrap_file)
        players = {player["id"]: player for player in bootstrap["elements"]}
        fixtures = {fixture["id"]: fixture for fixture in read_gzip(fixture_file)}
        if not all(
            int(row["element"]) in players and int(row["fixture"]) in fixtures
            for row in forecasts
        ):
            continue
        for row in forecasts:
            player = players[int(row["element"])]
            fixture = fixtures[int(row["fixture"])]
            if (
                player["code"] != int(row["code"])
                or fixture["event"] != int(row["gw"])
                or player["team"] not in (fixture["team_h"], fixture["team_a"])
            ):
                break
        else:
            return bootstrap, fixtures, stamp_time(fixture_file)

    raise ValueError("The latest forecasts have no matching local FPL fixture snapshot.")


def stamp_time(path):
    stamp = path.name.split("_", 1)[0]
    captured_at = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return captured_at.isoformat().replace("+00:00", "Z")


def team_news():
    """Read FPL availability from the newest local bootstrap-static snapshot.

    Returns the players keyed by code, the gameweek FPL's chance of playing refers to, and the
    time the snapshot was taken.
    """
    snapshots = [
        path
        for folder in (LIVE_INPUTS, FPL_SNAPSHOTS)
        for path in folder.rglob("*_bootstrap-static.json.gz")
    ]
    if not snapshots:
        raise ValueError("No local FPL bootstrap-static snapshot for team news.")
    newest = max(snapshots, key=lambda path: (path.name, path.parts[-5] == "live_inputs"))
    bootstrap = read_gzip(newest)
    players = {player["code"]: player for player in bootstrap["elements"]}
    next_gw = next((event["id"] for event in bootstrap["events"] if event["is_next"]), None)
    return players, next_gw, stamp_time(newest)


def availability(player, is_next):
    """FPL gives a chance of playing for its next gameweek only.

    For any other gameweek the current news is context, not a statement about that match.
    """
    clear = {"availability": "available", "chanceOfPlaying": None, "news": "", "newsAdded": None}
    if player is None:
        return clear
    status = player["status"]
    if status == "u" or DEPARTED.search(player["news"]):
        return {**clear, "availability": "departed", "news": player["news"], "newsAdded": player["news_added"]}
    chance = player["chance_of_playing_next_round"] if is_next else None
    if not is_next:
        state = "available" if status == "a" else "unconfirmed"
    elif status in OUT_STATUSES or chance == 0:
        state = "out"
    elif status == "d" or chance in DOUBTFUL_CHANCES:
        state = "doubtful"
    else:
        state = "available"
    if state == "available":
        return {**clear, "chanceOfPlaying": chance}
    return {
        "availability": state,
        "chanceOfPlaying": chance,
        "news": player["news"],
        "newsAdded": player["news_added"],
    }


def back_by(news, news_added, kickoff):
    """True when FPL's news gives a return date on or before the day of the match.

    The news leaves out the year, so it is the first such date from when the news was added.
    """
    match = RETURN_DATE.search(news)
    if not (match and news_added and kickoff):
        return False
    added = datetime.fromisoformat(news_added).date()
    returns = datetime.strptime(f"{match[1]} {added.year}", "%d %b %Y").date()
    if returns < added:
        returns = returns.replace(year=added.year + 1)
    return returns <= datetime.fromisoformat(kickoff).date()


def match_news(player, is_next, kickoff, other_kickoffs):
    """Team news as it applies to one match.

    FPL gives one chance of playing per gameweek. In a double gameweek, a return date that falls
    between the two matches means the later one is not ruled out.
    """
    row = availability(player, is_next)
    news, added = row["news"], row["newsAdded"]
    if row["availability"] == "out" and back_by(news, added, kickoff) and not all(
        back_by(news, added, other) for other in other_kickoffs
    ):
        row = {**row, "availability": "unconfirmed", "chanceOfPlaying": None}
    # Only the end of a ban is firm enough to drop "if they play".
    row["dueBack"] = bool(
        row["availability"] == "unconfirmed" and SUSPENDED.search(news) and back_by(news, added, kickoff)
    )
    return row


def without_forecast(featured_row, player, gw, teams, fixtures):
    """A featured player with no forecast for a gameweek still gets a row saying why."""
    club = player["team"] if player else None
    plays = any(f["event"] == gw and club in (f["team_h"], f["team_a"]) for f in fixtures.values())
    return {
        "name": featured_row["full_name"],
        "club": teams[club]["name"] if club in teams else "",
        "position": featured_row["position"],
        "opponent": None,
        "venue": None,
        "probability": None,
        "availability": "no_forecast" if plays or club is None else "no_match",
        "chanceOfPlaying": None,
        "news": "",
        "newsAdded": None,
        "dueBack": False,
    }


def data_coverage(issued_at, fixtures):
    """Which results the published forecast was built from, as recorded by its run."""
    with (ROOT / "forecasts/runs.jsonl").open(encoding="utf-8") as source:
        runs = [json.loads(line) for line in source]
    run = next((r for r in runs if r["run_at"] == issued_at and r.get("appended")), None)
    if run is None:
        return None
    # Runs before data_through_gw was recorded only used gameweeks FPL had checked.
    through = run.get("data_through_gw", run.get("latest_finished_gw"))
    return {
        "throughGw": through,
        "extraMatches": run.get("data_extra_matches", 0),
        "missingGws": [gw for gw in range(through + 1, run["next_gw"])],
        "shotsMissingGws": run.get("shots_missing_gws", []),
    }


def week_order(row):
    return (LAST.get(row["availability"], 0), -(row["probability"] or 0), row["name"])


def latest_forecasts(featured):
    archive = csv_rows(ROOT / "forecasts/archive.csv")
    issued_at = max(row["issued_at"] for row in archive)
    rows = [row for row in archive if row["issued_at"] == issued_at and row["code"] in featured]
    if not rows:
        raise ValueError("The latest archive run has no featured-player forecasts.")

    bootstrap, fixtures, snapshot_at = local_fixture_data(issued_at, rows)
    teams = {team["id"]: team for team in bootstrap["teams"]}
    players = {player["id"]: player for player in bootstrap["elements"]}
    deadlines = {event["id"]: event["deadline_time"] for event in bootstrap["events"]}
    news, next_gw, team_news_at = team_news()
    kickoffs = defaultdict(list)
    for row in rows:
        kickoffs[row["code"], int(row["gw"])].append(fixtures[int(row["fixture"])]["kickoff_time"])
    week_rows = defaultdict(list)
    week_codes = defaultdict(set)
    seen = set()
    for row in rows:
        gw = int(row["gw"])
        fixture_id = int(row["fixture"])
        key = (row["code"], fixture_id)
        if key in seen:
            raise ValueError(f"Duplicate latest forecast for player and fixture {key}.")
        seen.add(key)
        if datetime.fromisoformat(issued_at) >= datetime.fromisoformat(deadlines[gw]):
            raise ValueError(f"Forecast for GW{gw} was issued after its gameweek deadline.")

        fixture = fixtures[fixture_id]
        club_id = players[int(row["element"])]["team"]
        home = club_id == fixture["team_h"]
        opponent_id = fixture["team_a"] if home else fixture["team_h"]
        probability = float(row["p"])
        if not 0.0 <= probability <= 1.0:
            raise ValueError(f"Invalid probability for player and fixture {key}.")

        horizon = int(row["horizon"])
        team_news_row = match_news(
            news.get(int(row["code"])), gw == next_gw, fixture["kickoff_time"], kickoffs[row["code"], gw]
        )
        week_codes[(gw, horizon)].add(row["code"])
        week_rows[(gw, horizon)].append({
            "name": featured[row["code"]]["full_name"],
            "club": teams[club_id]["name"],
            "position": featured[row["code"]]["position"],
            "opponent": teams[opponent_id]["name"],
            "venue": "Home" if home else "Away",
            "probability": probability,
            **team_news_row,
        })

    by_code = {str(player["code"]): player for player in bootstrap["elements"]}
    for (gw, horizon), forecasts in week_rows.items():
        forecasts.extend(
            without_forecast(featured_row, by_code.get(code), gw, teams, fixtures)
            for code, featured_row in featured.items()
            if code not in week_codes[(gw, horizon)]
        )

    return {
        "issuedAt": issued_at,
        "snapshotAt": snapshot_at,
        "teamNewsAt": team_news_at,
        "modelVersion": rows[0]["model_version"],
        "dataCoverage": data_coverage(issued_at, fixtures),
        "gameweeks": [
            {
                "number": gw,
                "horizon": horizon,
                "isNext": gw == next_gw,
                "deadline": deadlines[gw],
                "forecasts": sorted(forecasts, key=week_order),
            }
            for (gw, horizon), forecasts in sorted(week_rows.items())
        ],
    }


def live_record(featured):
    """Compare the last next-gameweek forecast saved before each deadline with what happened."""
    saved = {}
    for row in csv_rows(ROOT / "forecasts/archive.csv"):
        gw = int(row["gw"])
        if gw < FIRST_LIVE_GW or row["horizon"] != "1" or row["issued_at"] >= row["deadline"]:
            continue
        key = (gw, int(row["element"]), int(row["fixture"]))
        if key not in saved or row["issued_at"] > saved[key]["issued_at"]:
            saved[key] = row

    results = {}
    for path in RESULTS.glob("gw*.json.gz"):
        gw = int(path.name.split(".")[0][2:])
        for player in read_gzip(path)["elements"]:
            for match in player["explain"]:
                stats = {item["identifier"]: item["value"] for item in match["stats"]}
                results[gw, player["id"], match["fixture"]] = stats

    weeks = {}
    for key, row in saved.items():
        stats = results.get(key, {})
        if not stats.get("minutes"):
            continue
        week = weeks.setdefault(key[0], {
            group: {"appearances": 0, "expected": 0.0, "scored": 0} for group in ("all", "featured")
        })
        for group in ("all", "featured") if row["code"] in featured else ("all",):
            week[group]["appearances"] += 1
            week[group]["expected"] += float(row["p"])
            week[group]["scored"] += stats.get("goals_scored", 0) > 0

    return [{"number": gw, **week} for gw, week in sorted(weeks.items())]


def saved_evaluation(featured):
    metrics = {
        (row["model"], int(row["horizon"])): row
        for row in csv_rows(EVALUATION / "metrics.csv")
        if row["players"] == "all"
    }
    expected_rows = {(model, h) for model in ("forecast", "same_chance_for_all") for h in (1, 2, 3)}
    if set(metrics) != expected_rows:
        raise ValueError("The saved evaluation needs one forecast and one flat row per horizon.")
    if any(metrics["forecast", h]["appearances"] != metrics["same_chance_for_all", h]["appearances"] for h in (1, 2, 3)):
        raise ValueError("The forecast and flat rows must cover the same appearances.")

    player_rows = [
        {
            "name": featured[row["code"]]["full_name"],
            "appearances": int(row["apps"]),
            "scored": int(row["scored"]),
            "expected": float(row["expected"]),
        }
        for row in csv_rows(EVALUATION / "players.csv")
    ]

    return {
        "window": EVALUATION_WINDOW,
        "featuredAppearances": sum(row["appearances"] for row in player_rows),
        "featuredScored": sum(row["scored"] for row in player_rows),
        "featuredExpected": sum(row["expected"] for row in player_rows),
        "players": player_rows,
        "horizons": [
            {
                "horizon": h,
                "appearances": int(metrics["forecast", h]["appearances"]),
                "forecastRate": float(metrics["forecast", h]["mean_forecast"]),
                "observedRate": float(metrics["forecast", h]["scored_rate"]),
                "logLoss": float(metrics["forecast", h]["log_loss"]),
                "logLossInterval": [float(metrics["forecast", h]["log_loss_low"]),
                                    float(metrics["forecast", h]["log_loss_high"])],
                "flatLogLoss": float(metrics["same_chance_for_all", h]["log_loss"]),
                "flatRate": float(metrics["same_chance_for_all", h]["mean_forecast"]),
            }
            for h in (1, 2, 3)
        ],
    }


def main():
    players = csv_rows(ROOT / "data/featured/featured20.csv")
    featured = {row["code"]: row for row in players}
    data = {
        "season": "2026–27",
        "featuredCount": len(featured),
        "pageviewWindow": players[0]["window"].split(".."),
        "forecast": latest_forecasts(featured),
        "liveRecord": live_record(featured),
        "evaluation": saved_evaluation(featured),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)} for GW " + ", ".join(
        str(week["number"]) for week in data["forecast"]["gameweeks"]
    ))


if __name__ == "__main__":
    main()
