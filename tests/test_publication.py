"""Publication invariants. No API requests, inference, or writes to the archive."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from urllib.error import URLError

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "site/scripts"))
import collect  # noqa: E402
import export_data as site  # noqa: E402
import release  # noqa: E402
from verify import material_hash  # noqa: E402

NOW = "2026-12-13T19:15:00Z"
CUTOFF = "2026-12-19T11:00:00Z"
ISSUE = "2026-12-12T22:10:16Z"


@pytest.fixture(scope="module")
def pilot():
    # Keep the pilot reproducible after the live files advance.
    rows, issues, state, outcomes, featured = site.inputs()
    rows = [r for r in rows if r["issued_at"] <= ISSUE]
    issues = [i for i in issues if i["issuedAt"] <= ISSUE]
    state = {"season": site.pub.SEASON, "schema": site.pub.SCHEMA,
             "observation": issues[-1]["observation"], "fixtures": {}, "deadlines": {"38": "2027-05-23T12:30:00Z"}}
    for issue in issues:
        state["fixtures"].update(issue["fixtures"])
        state["deadlines"].update(issue["deadlines"])
    original = {}
    for gw in (13, 14):
        result = deepcopy(outcomes[gw])
        for change in reversed(result["changes"]):
            for pair, before in change["before"].items():
                if before is None:
                    result["matches"].pop(pair)
                else:
                    result["matches"][pair] = before
        result.update(changes=[], checkedAt=NOW)
        original[gw] = result
    return rows, issues, deepcopy(state), original, featured


def test_audit_totals_and_original_probabilities(pilot):
    data = site.build_data(*pilot, NOW)
    assert data["published"] == [14, 15, 16, 17]
    assert [w["number"] for w in data["forecast"]["gameweeks"]] == [16, 17, 18]
    assert [w["phase"] for w in data["weeks"]][:3] == ["checked", "checked", "locked"]
    haaland = data["forecast"]["gameweeks"][0]["forecasts"][0]
    assert haaland["code"] == "223094" and haaland["fixture"] == "158"
    assert haaland["probability"] == 0.518734 and len(haaland["revisions"]) == 8
    assert haaland["opponent"] == "Hull City"
    assert len({r["version"] for r in data["weeks"][0]["forecasts"][0]["revisions"]}) > 1
    scores = data["liveScores"]
    assert (scores["appearances"], round(scores["expected"], 2), scores["scored"]) == (370, 41.24, 38)
    assert round(scores["probability"]["brier"], 5) == 0.08756
    assert round(scores["probability"]["logLoss"], 5) == 0.31568
    assert sum(w["featured"]["appearances"] for w in data["liveRecord"]) == 32
    assert round(sum(w["featured"]["expected"] for w in data["liveRecord"]), 2) == 6.36
    assert sum(w["featured"]["scored"] for w in data["liveRecord"]) == 5
    assert [round(h["logLoss"], 3) for h in data["evaluation"]["matched"]] == [0.319, 0.321, 0.323]
    assert {h["appearances"] for h in data["evaluation"]["matched"]} == {2036}
    assert data["adjustment"]["same"] == 338


def test_every_featured_player_has_a_stable_profile(pilot):
    data = site.build_data(*pilot, NOW)
    profiles = {p["code"]: p["slug"] for p in data["players"]}
    assert len(profiles) == len(data["players"]) == data["featuredCount"] == 21
    assert data["cohortCount"] == len(data["evaluation"]["players"]) == 20
    assert profiles.keys() == pilot[-1].keys()
    assert profiles["223094"] == "erling-haaland-223094"
    assert profiles["244851"] == "cole-palmer-244851"
    assert profiles["141746"] == "bruno-fernandes-141746"
    assert profiles["224117"] == "viktor-gyokeres-224117"
    assert profiles["184029"] == "martin-odegaard-184029"
    assert profiles["551499"] == "victor-munoz-551499"
    assert profiles["475168"] == "joao-pedro-475168"
    assert site.build_data(*pilot, CUTOFF)["players"] == data["players"]


def test_joao_pedro_history_and_original_group(pilot):
    rows, issues, state, outcomes, featured = deepcopy(pilot)
    # Give the new player an appearance to check that only the full sample changes.
    outcomes[14]["matches"]["165-134"] = [475168, 60, 1]
    data = site.build_data(rows, issues, state, outcomes, featured, NOW)
    pedro = next(p for p in data["players"] if p["code"] == "475168")
    assert pedro["name"] == "João Pedro" and not pedro["inCohort"]
    assert set(pedro["alternateNames"]) == {"Joao Pedro", "João Pedro Junqueira de Jesus"}
    assert not any(p["code"] == pedro["code"] for p in data["evaluation"]["players"])
    assert data["liveScores"]["appearances"] == 371 and data["liveScores"]["scored"] == 39
    assert sum(w["featured"]["appearances"] for w in data["liveRecord"]) == 32
    assert sum(w["featured"]["scored"] for w in data["liveRecord"]) == 5
    history = [r for w in data["weeks"] for r in w["forecasts"] if r["code"] == pedro["code"]]
    assert history[1]["status"] == "scored"
    assert all(r["club"] == "Chelsea" and r["position"] == "FWD" for r in history)
    assert [r["probability"] for r in history[-3:]] == [0.283362, 0.256262, 0.275653]
    assert history[-3]["availability"] == "unconfirmed"


def test_joao_pedro_availability_refresh(pilot):
    rows, issues, state, outcomes, featured = deepcopy(pilot)
    bootstrap = {"events": [{"id": 1, "deadline_time": "2026-08-21T17:30:00Z", "is_next": False},
                            {"id": 16, "is_next": True}],
                 "elements": [{"code": 475168, "team": 6, "status": "d", "news_added": NOW,
                               "chance_of_playing_next_round": 50}]}
    state["observation"] = site.pub.observation(bootstrap, NOW)
    board = site.build_data(rows, issues, state, outcomes, featured, NOW)["forecast"]["gameweeks"]
    matches = [next(r for r in w["forecasts"] if r["code"] == "475168") for w in board]
    assert matches[0]["availability"] == "doubtful"
    assert [r["chanceOfPlaying"] for r in matches] == [50, None, None]


def test_missing_history_cannot_publish_an_empty_profile(pilot):
    rows, issues, state, outcomes, featured = pilot
    extra = dict(featured["223094"], code="999999", title="No history")
    with pytest.raises(ValueError, match="Missing featured player history.*999999"):
        site.build_data(rows, issues, state, outcomes, {**featured, extra["code"]: extra}, NOW)


def test_deadline_and_last_week_do_not_promote_old_issues(pilot):
    closed = site.build_data(*pilot, CUTOFF)
    assert not closed["forecast"]["gameweeks"] and closed["forecast"]["next"] == 17
    assert closed["weeks"][3]["phase"] == "locked"
    assert closed["weeks"][4]["phase"] == "earlier" and closed["weeks"][4]["horizon"] == 2
    final = site.build_data(*pilot, "2027-06-01T00:00:00Z")
    assert final["forecast"]["next"] is None and not final["forecast"]["gameweeks"]
    assert {14, 15, 16, 17} <= set(final["published"])
    assert all(w["phase"] in ("locked", "checked") for w in final["weeks"])


def test_late_completion_and_duplicate_issue(pilot):
    rows, issues, state, outcomes, featured = deepcopy(pilot)
    issues[-1]["completedAt"] = CUTOFF
    data = site.build_data(rows, issues, state, outcomes, featured, NOW)
    assert data["forecast"]["issuedAt"] == issues[-2]["issuedAt"]
    rows[-1] = rows[-2]
    with pytest.raises(ValueError, match="Duplicate"):
        site.build_data(rows, issues, state, outcomes, featured, NOW)


def test_transfer_and_postponement_keep_frozen_opponents(pilot):
    rows, issues, state, outcomes, featured = deepcopy(pilot)
    state["observation"]["players"]["223094"]["team"] = 1
    state["fixtures"]["158"]["gw"] = 19
    data = site.build_data(rows, issues, state, outcomes, featured, NOW)
    old = next(r for r in data["weeks"][1]["forecasts"] if r["code"] == "223094")
    assert old["club"] == "Man City" and old["status"] == "scored"
    moved = next(r for r in data["weeks"][3]["forecasts"] if r["code"] == "223094")
    assert moved["status"] == "moved" and moved["movedTo"] == 19 and moved["opponent"] == "Hull City"
    assert not any(r.get("fixture") == "158" for r in data["forecast"]["gameweeks"][0]["forecasts"])


def test_observation_changes_no_probabilities(pilot):
    rows, issues, state, outcomes, featured = deepcopy(pilot)
    state["observation"]["players"]["223094"].update(status="d", chance_of_playing_next_round=25)
    state["observation"]["observedAt"] = NOW
    board = site.build_data(rows, issues, state, outcomes, featured, NOW)["forecast"]
    assert board["teamNewsAt"] == NOW and board["issuedAt"] == ISSUE
    assert board["gameweeks"][0]["forecasts"][0]["probability"] == 0.518734
    assert [w["forecasts"][0]["chanceOfPlaying"] for w in board["gameweeks"]] == [25, None, None]


def test_verified_double_missing_and_correction():
    bootstrap = {"events": [{"id": 1, "deadline_time": "2026-08-01T12:00:00Z"},
                            {"id": 13, "finished": True, "data_checked": True, "deadline_time": "2026-12-01T12:00:00Z"}],
                 "elements": [{"id": 17, "code": 18}]}
    fixtures = [{"id": i, "finished": True, "event": 13} for i in (101, 102)]
    keys = {(13, 17, i): 18 for i in (101, 102)}
    matches = [{"fixture": 101, "stats": [{"identifier": "minutes", "value": 0}]},
               {"fixture": 102, "stats": [{"identifier": "minutes", "value": 40},
                                           {"identifier": "goals_scored", "value": 3}]}]
    payload = {"elements": [{"id": 17, "explain": matches}]}
    args = (bootstrap, fixtures, 13, payload, keys)
    record = site.pub.checked_outcomes(*args, NOW, "first")
    row = {"element": "17", "fixture": "101", "code": "18"}
    assert site.outcome(row, record)["status"] == "absent"
    assert site.outcome(dict(row, fixture="103"), record)["status"] == "unresolved"
    assert site.outcome(dict(row, fixture="102"), record)["status"] == "scored"
    matches[1]["stats"][1]["value"] = 0
    corrected = site.pub.checked_outcomes(*args, CUTOFF, "second", record)
    assert site.outcome(dict(row, fixture="102"), corrected)["corrected"]
    assert corrected["changes"][0]["before"]["17-102"] == [18, 40, 1]
    matches.append(matches[0])
    with pytest.raises(ValueError, match="Duplicate"):
        site.pub.checked_outcomes(*args, CUTOFF, "bad")
    bootstrap["elements"][0]["code"] = 19
    with pytest.raises(ValueError, match="code mismatch"):
        site.pub.checked_outcomes(*args, CUTOFF, "bad")


def test_fetch_failure_keeps_last_snapshot(pilot, monkeypatch, tmp_path):
    saved = tmp_path / "latest.json"
    saved.write_text(json.dumps(pilot[2]))
    monkeypatch.setattr(collect, "STATE", saved)

    def failed(endpoint):
        if endpoint == "fixtures":
            raise URLError("offline")
        return b"{}"

    monkeypatch.setattr(collect, "request", failed)
    with pytest.raises(URLError):
        collect.update(pilot[0])
    assert json.loads(saved.read_text()) == pilot[2]


def test_stale_production_and_indexing_hash():
    manifest = {"origin": release.ORIGIN, "pages": {release.ORIGIN: "hash"}, "state": "new", "expires": CUTOFF}
    release.check(manifest, "new", NOW)
    with pytest.raises(ValueError):
        release.check(manifest, "new", CUTOFF)
    with pytest.raises(ValueError):
        release.check(manifest, "old", NOW)
    text = '<time data-observed datetime="then">then</time> Chance 51.9%'
    assert material_hash(text) == material_hash(text.replace("then", "now"))
    assert material_hash(text) != material_hash(text.replace("51.9", "52.2"))


def test_ties_and_invalid_identity(pilot):
    rows, issues, state, outcomes, featured = deepcopy(pilot)
    second = next(r for r in rows if r["issued_at"] == ISSUE and r["horizon"] == "1" and r["code"] == "244851")
    second["p"] = "0.518734"
    data = site.build_data(rows, issues, state, outcomes, featured, NOW)
    assert [r["name"] for r in data["forecast"]["gameweeks"][0]["forecasts"][:2]] == ["Cole Palmer", "Erling Haaland"]
    outcomes[14]["matches"]["411-133"][0] = 0
    with pytest.raises(ValueError, match="Invalid outcome"):
        site.build_data(rows, issues, state, outcomes, featured, NOW)


def test_indexnow_changed_pages_only(monkeypatch, tmp_path):
    origin = release.ORIGIN
    current = {"origin": origin, "pages": {origin: "old", origin + "results/": "new"}}
    checkpoint = tmp_path / "indexnow.json"
    release.save(checkpoint, {"pages": {origin: "old", origin + "results/": "before"}})
    posts = []

    class Response:
        status = 202

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def post(request, **kwargs):
        posts.append(json.loads(request.data))
        return Response()

    monkeypatch.setenv("INDEXNOW_KEY", "test-key-1234")
    monkeypatch.setattr(release, "get", lambda url: "test-key-1234" if url.endswith(".txt") else json.dumps(current))
    monkeypatch.setattr(release, "urlopen", post)
    release.notify(current, checkpoint)
    release.notify(current, checkpoint)
    assert len(posts) == 1 and posts[0]["urlList"] == [origin + "results/"]
