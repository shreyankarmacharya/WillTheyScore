"""Build the board, individual histories and the season record from the same verified rows."""
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import unicodedata

SITE = Path(__file__).resolve().parents[1]
ROOT = SITE.parent
sys.path.insert(0, str(ROOT / "scripts"))
import publication as pub  # noqa: E402

EVALUATION = ROOT / "evaluation"
OUTPUT = SITE / "src/data/site.json"
EVALUATION_WINDOW = "GW1–13"
NAMES = {"141746": "Bruno Fernandes", "551499": "Víctor Muñoz", "475168": "João Pedro"}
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


def plain_name(name):
    name = name.replace("Ø", "O").replace("ø", "o")
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()


def profile_slug(player):
    """Use the saved title, independent of display-name and club changes."""
    name = plain_name(player["title"].partition(" (")[0]).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    return f'{slug}-{player["code"]}'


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


def week_order(row):
    return (LAST.get(row["availability"], 0), -(row["probability"] or 0), row["name"])


def saved_evaluation(featured):
    source = pub.read_csv(EVALUATION / "metrics.csv")
    metrics = {
        (row["model"], int(row["horizon"])): row
        for row in source
        if row["players"] == "all"
    }
    expected_rows = {(model, h) for model in ("forecast", "same_chance_for_all") for h in (1, 2, 3)}
    if set(metrics) != expected_rows:
        raise ValueError("The saved evaluation needs one forecast and one flat row per horizon.")
    if any(metrics["forecast", h]["appearances"] != metrics["same_chance_for_all", h]["appearances"] for h in (1, 2, 3)):
        raise ValueError("The forecast and flat rows must cover the same appearances.")

    player_rows = [
        {
            "name": featured[row["code"]]["full_name"], "code": row["code"],
            "appearances": int(row["apps"]),
            "scored": int(row["scored"]),
            "expected": float(row["expected"]),
        }
        for row in pub.read_csv(EVALUATION / "players.csv")
    ]

    return {
        "window": EVALUATION_WINDOW,
        "matched": [{"horizon": int(r["horizon"]), "appearances": int(r["appearances"]),
                     "logLoss": float(r["log_loss"]), "brier": float(r["brier"])}
                    for r in source if r["players"] == "all_same_matches" and r["model"] == "forecast"],
        "featuredAppearances": sum(row["appearances"] for row in player_rows),
        "featuredScored": sum(row["scored"] for row in player_rows),
        "featuredExpected": math.fsum(row["expected"] for row in player_rows),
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


def news_player(flag):
    if not flag:
        return None
    if "news" in flag:
        return flag
    parts = [flag.get("condition")]
    if flag.get("returnDate"):
        parts.append(("Suspended until " if flag["suspended"] else "Expected back ") + flag["returnDate"])
    return {**flag, "status": "u" if flag.get("departed") else flag["status"],
            "news": " - ".join(filter(None, parts))}


def validate_issue(issue, rows):
    if (issue["schema"] != pub.SCHEMA or issue["season"] != pub.SEASON or issue["cohort"] != pub.COHORT
            or len(rows) != issue["rows"] or issue["cutoff"] != issue["deadlines"][str(issue["next"])]):
        raise ValueError("Invalid publication context")
    roles = {}
    for role, members in issue["roles"].items():
        club, position = role.split("-")
        for element, code in members.items():
            if element in roles:
                raise ValueError("Duplicate player identity")
            roles[element] = (str(code), int(club), position)
    seen = set()
    for row in rows:
        gw, lead = int(row["gw"]), int(row["horizon"])
        key = row["code"], row["fixture"]
        code, team, _ = roles[row["element"]]
        fixture = issue["fixtures"][row["fixture"]]
        if key in seen or code != row["code"] or team not in (fixture["home"], fixture["away"]):
            raise ValueError(f"Duplicate or mismatched player-fixture {key}")
        if (row["deadline"] != issue["cutoff"] or issue["version"] != row["model_version"]
                or gw != fixture["gw"] or lead not in (1, 2, 3) or gw != issue["next"] + lead - 1
                or not all(0 < float(row[field]) < 1 for field in ("p", "p_base"))):
            raise ValueError(f"Inconsistent forecast for {key}")
        seen.add(key)
    return roles


def history_index(archive, issues, now):
    batches = defaultdict(list)
    for row in archive:
        batches[row["issued_at"]].append(row)
    if len(issues) != len(batches) or {i["issuedAt"] for i in issues} != batches.keys():
        raise ValueError("Forecast and issue records diverge")
    histories = defaultdict(lambda: defaultdict(list))
    for issue in sorted(issues, key=lambda i: i["issuedAt"]):
        stamp = issue["issuedAt"]
        rows = batches[stamp]
        roles = validate_issue(issue, rows)
        finished = issue["completedAt"] or stamp
        if stamp > finished or finished >= issue["cutoff"] or finished > now:
            continue
        for r in rows:
            gw = int(r["gw"])
            if gw < pub.FIRST_LIVE_GW:
                continue
            fx = issue["fixtures"][r["fixture"]]
            if finished >= issue["deadlines"][r["gw"]] or (fx["kickoff"] and finished >= fx["kickoff"]):
                continue
            code, club, position = roles[r["element"]]
            home = fx["home"] == club
            histories[gw][code, r["fixture"]].append({
                "issue": issue, "code": code, "element": r["element"], "fixture": r["fixture"],
                "probability": float(r["p"]), "base": float(r["p_base"]), "horizon": int(r["horizon"]),
                "position": position, "team": club, "club": issue["teams"][str(club)],
                "opponent": issue["teams"][str(fx["away"] if home else fx["home"])],
                "venue": "Home" if home else "Away", "kickoff": fx["kickoff"],
                "issuedAt": stamp, "version": issue["version"],
            })
    return histories


def pick(history, cutoff):
    eligible = [r for r in history if (r["issue"]["completedAt"] or r["issuedAt"]) < cutoff]
    # Never relabel a two- or three-week prediction as the final one-week issue.
    return min(eligible[::-1], key=lambda r: r["horizon"], default=None)


def outcome(row, result):
    if not result:
        return {"status": "pending"}
    pair = f'{row["element"]}-{row["fixture"]}'
    checked = result["matches"].get(pair)
    if checked is None:
        return {"status": "unresolved"}
    code, minutes, scored = checked
    if code != int(row["code"]) or minutes < 0 or scored not in (0, 1) or (scored and not minutes):
        raise ValueError(f"Invalid outcome for {pair}")
    return {"status": "scored" if scored else "played" if minutes else "absent", "minutes": minutes,
            "corrected": any(pair in c["before"] for c in result["changes"])}


def scores(played):
    count = len(played)
    record = {"appearances": count, "expected": math.fsum(r["probability"] for r in played),
              "scored": sum(r["status"] == "scored" for r in played)}
    for field in ("probability", "base"):
        pairs = [(r[field], int(r["status"] == "scored")) for r in played]
        if pairs:
            record[field] = {
                "brier": math.fsum((p - y) ** 2 for p, y in pairs) / count,
                "logLoss": -math.fsum(math.log(p if y else 1 - p) for p, y in pairs) / count,
            }
    return record


def current_fixture(row, gw, state):
    current = state["fixtures"].get(row["fixture"])
    frozen = row["issue"]["fixtures"][row["fixture"]]
    if not current or current["gw"] != gw or any(current[k] != frozen[k] for k in ("home", "away")):
        return False
    return True


def build_data(archive, issues, state, results, featured, now):
    if state["season"] != pub.SEASON or state["schema"] != pub.SCHEMA:
        raise ValueError("Invalid publication state")
    # Both accuracy comparisons use the original group, even as the board grows.
    evaluation = saved_evaluation(featured)
    cohort = {p["code"] for p in evaluation["players"]}
    history = history_index(archive, issues, now)
    deadlines = state["deadlines"]
    latest = max((h[-1]["issue"] for pairs in history.values() for h in pairs.values()),
                 key=lambda i: i["issuedAt"])
    observation = state["observation"]
    # A forecast can arrive before the independent refresh. Prefer its own newer context.
    if latest.get("observation") and latest["observation"]["observedAt"] > observation["observedAt"]:
        observation = latest["observation"]
        state = {**state, "fixtures": {**state["fixtures"], **latest["fixtures"]}}
        deadlines = {**deadlines, **latest["deadlines"]}
    next_gw = min((int(g) for g, d in deadlines.items() if d > now), default=None)
    weeks, live, board, evaluated = [], [], [], []
    counted = set()
    for gw, pairs in sorted(history.items()):
        deadline = deadlines[str(gw)]
        locked = deadline <= now
        result = results.get(gw) if locked else None
        if result and (result["schema"] != pub.SCHEMA or result["season"] != pub.SEASON
                       or result["gw"] != gw or not deadline <= result["checkedAt"] <= now):
            raise ValueError(f"Invalid check for GW{gw}")
        selected = [r for h in pairs.values() if (r := pick(h, deadline))]
        if not selected:
            continue
        issue = max(selected, key=lambda r: r["issuedAt"])["issue"]
        current = not locked and latest["next"] == next_gw and issue == latest and now < latest["cutoff"]
        starts = defaultdict(list)
        for r in selected:
            if current_fixture(r, gw, state):
                starts[r["code"]].append(state["fixtures"][r["fixture"]]["kickoff"])
        rows, played = [], []
        missing = 0
        for row in selected:
            code, fixture = row["code"], row["fixture"]
            matches = current_fixture(row, gw, state)
            checked = outcome(row, result) if matches else {"status": "moved"}
            if row["horizon"] == 1 and result:
                if checked["status"] == "unresolved":
                    missing += 1
                elif checked.get("minutes", 0) > 0:
                    if (code, fixture) in counted:
                        raise ValueError("Appearance counted twice")
                    counted.add((code, fixture))
                    played.append({**row, **checked})
            if code not in featured:
                continue
            versions = pairs[code, fixture]
            flag = observation["players"].get(code) if not locked else None
            kickoff = state["fixtures"][fixture]["kickoff"] if matches else row["kickoff"]
            news = match_news(news_player(flag), observation["next"] == gw, kickoff, starts[code])
            if not locked and flag is None:
                news["availability"] = "unconfirmed"
            if not locked and flag and row["team"] != flag["team"]:
                news["availability"] = "departed"
                news["news"] = "Club changed since this forecast"
            if not locked and (not matches or (kickoff and kickoff <= now)):
                news["availability"] = "no_forecast"
            rows.append({
                **{k: v for k, v in row.items() if k != "issue"}, **checked, **news,
                "name": featured[code]["full_name"], "aliases": featured[code]["aliases"],
                "gw": gw, "kickoff": kickoff, "originalKickoff": row["kickoff"],
                "movedTo": state["fixtures"].get(fixture, {}).get("gw") if not matches else None,
                "revisions": [{key: r[key] for key in ("issuedAt", "horizon", "probability", "version")}
                              for r in versions if (r["issue"]["completedAt"] or r["issuedAt"]) < deadline],
            })
        record = None
        if result and any(r["horizon"] == 1 for r in selected):
            evaluated.extend(played)
            record = {"number": gw, "all": scores(played),
                      "featured": scores([r for r in played if r["code"] in cohort]),
                      "missing": missing, "checkedAt": result["checkedAt"],
                      "changes": [{"at": c["at"], "count": len(c["before"])} for c in result["changes"]]}
            live.append(record)
        phase = "checked" if result else "locked" if locked else "upcoming" if current else "earlier"
        week = {
            "number": gw, "phase": phase, "deadline": deadline, "issuedAt": issue["issuedAt"],
            "snapshotAt": issue["snapshotAt"], "exact": issue["exact"], "revision": issue["revision"],
            "completedAt": issue["completedAt"], "dataCoverage": issue["coverage"], "record": record,
            "horizon": gw - issue["next"] + 1, "isNext": gw == next_gw, "current": current,
            "forecasts": sorted(rows, key=week_order), "version": issue["version"],
            "fixtureCount": sum(f["gw"] == gw for f in issue["fixtures"].values()),
            "issues": len({r["issuedAt"] for h in pairs.values() for r in h}),
        }
        weeks.append(week)
        if current:
            shown = [r for r in rows if r["issuedAt"] == latest["issuedAt"] and r["status"] != "moved"]
            teams = {int(t): {"name": name} for t, name in latest["teams"].items()}
            fixtures = {k: {"event": f["gw"], "team_h": f["home"], "team_a": f["away"]}
                        for k, f in state["fixtures"].items()}
            for code, player in featured.items():
                if not any(r["code"] == code for r in shown):
                    blank = without_forecast(player, observation["players"].get(code), gw, teams, fixtures)
                    shown.append({**blank, "code": code, "aliases": player["aliases"]})
            board.append({**week, "forecasts": sorted(shown, key=week_order)})
    if not any(w["horizon"] == 1 and any(r["probability"] is not None for r in w["forecasts"]) for w in board):
        board = []
        for week in weeks:
            if week["current"]:
                week.update(current=False, phase="earlier")
    # Freeze the original four-week pilot, then add each subsequent week by its second lead.
    # Once a week has a history it never rolls off the archive.
    published = [w["number"] for w in weeks if w["number"] >= 14 and w["forecasts"]
                 and (w["number"] <= 17 or w["horizon"] <= 2 or w["phase"] in ("locked", "checked"))]
    missing_history = featured.keys() - {r["code"] for w in weeks for r in w["forecasts"]}
    if missing_history:
        raise ValueError(f"Missing featured player history for {sorted(missing_history)}")
    players = [
        {"slug": profile_slug(player), "code": player["code"], "name": player["full_name"],
         "alternateNames": player["alternateNames"], "inCohort": player["code"] in cohort}
        for player in featured.values()
    ]
    h1 = [r for r in archive if r["issued_at"] == latest["issuedAt"] and r["horizon"] == "1"]
    deltas = [abs(float(r["p"]) - float(r["p_base"])) * 100 for r in h1]
    return {
        "season": pub.SEASON.replace("-", "–"), "seasonId": pub.SEASON, "featuredCount": len(featured),
        "cohortCount": len(cohort), "pageviewWindow": next(iter(featured.values()))["window"].split(".."),
        "forecast": {"issuedAt": latest["issuedAt"], "snapshotAt": latest["snapshotAt"],
                     "teamNewsAt": observation["observedAt"], "modelVersion": latest["version"],
                     "dataCoverage": latest["coverage"], "gameweeks": board, "next": next_gw,
                     "lastDeadline": max(deadlines.values()), "cutoff": latest["cutoff"]},
        "weeks": weeks, "published": published, "players": players, "liveRecord": live,
        "liveScores": scores(evaluated), "evaluation": evaluation,
        "adjustment": {"gw": latest["next"], "count": len(deltas), "same": deltas.count(0),
                       "mean": math.fsum(deltas) / len(deltas), "max": max(deltas)} if deltas else None,
    }


def inputs():
    featured = {}
    for item in pub.site_players():
        code = item["code"]
        name = NAMES.get(code, item["full_name"])
        featured[code] = {**item, "full_name": name,
                          "alternateNames": sorted({item["full_name"], plain_name(name)} - {name}),
                          "aliases": " ".join([item["full_name"], item["title"], item["web_name"]])}
    return (pub.read_csv(ROOT / "forecasts/archive.csv"), pub.load_issues(),
            json.loads((pub.PUBLICATION / "latest.json").read_text()),
            {int(p.stem[2:]): json.loads(p.read_text()) for p in (pub.PUBLICATION / "results").glob("gw*.json")},
            featured)


def publication_state(data):
    # This fingerprint also changes at cutoff, even when no new data arrived.
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(payload).hexdigest()


def main():
    data = build_data(*inputs(), pub.utc())
    data["state"] = publication_state(data)
    data["expires"] = min((w["deadline"] for w in data["weeks"] if w["phase"] in ("upcoming", "earlier")), default=None)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print("Exported", data["published"], "with", len(data["players"]), "player histories")


if __name__ == "__main__":
    main()
