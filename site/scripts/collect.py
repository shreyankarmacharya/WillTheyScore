"""Collect once per publication job. Page builds need no network or private raw inputs."""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import publication as pub  # noqa: E402

RAW = ROOT / "data/raw"
RESULTS = pub.PUBLICATION / "results"
STATE = pub.PUBLICATION / "latest.json"


def read_snapshot(path):
    with gzip.open(path) as stream:
        return stream.read()


def stamp(path):
    return datetime.strptime(path.name.split("_")[0], "%Y%m%dT%H%M%SZ").replace(
        tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=1) + "\n")
    temp.replace(path)


def request(endpoint):
    url = f"https://fantasy.premierleague.com/api/{endpoint}/"
    with urlopen(Request(url, headers={"User-Agent": "WillTheyScore/0.3 (non-commercial research)"}),
                 timeout=30) as response:
        raw = response.read()
    time.sleep(2)
    return raw


def update(rows, *, local=False):
    if local:
        path = max(RAW.rglob("*_bootstrap-static.json.gz"), key=stamp)
        bootstrap = json.loads(read_snapshot(path))
        fixtures = json.loads(read_snapshot(path.with_name(path.name.replace("bootstrap-static", "fixtures"))))
        at = stamp(path)
    else:
        bootstrap = json.loads(request("bootstrap-static"))
        fixtures = json.loads(request("fixtures"))
        at = pub.utc()
    observation = pub.observation(bootstrap, at)
    keys = {(int(r["gw"]), int(r["element"]), int(r["fixture"])): int(r["code"]) for r in rows}
    target_ids = {key[2] for key in keys}
    state = {"schema": pub.SCHEMA, "season": pub.SEASON, "observation": observation,
             "deadlines": {str(e["id"]): e["deadline_time"] for e in bootstrap["events"]},
             "fixtures": {str(f["id"]): {"gw": f["event"], "kickoff": f["kickoff_time"],
                                         "home": f["team_h"], "away": f["team_a"]}
                          for f in fixtures if f["id"] in target_ids}}
    if len(state["fixtures"]) != len(target_ids) or not observation["players"]:
        raise ValueError("No current forecast context")
    updates = {}
    if STATE.exists():
        old = json.loads(STATE.read_text())
        if old["observation"]["observedAt"] > at:
            raise ValueError("Refusing older observations")
        old["observation"]["observedAt"] = at
        # A time-only check does not need a new commit or deployment.
        if old != state:
            updates[STATE] = state
    else:
        updates[STATE] = state
    checked = sorted(e["id"] for e in bootstrap["events"] if e["finished"] and e["data_checked"]
                     and e["id"] >= pub.FIRST_LIVE_GW and e["id"] in {k[0] for k in keys})
    for gw in checked:
        path = RESULTS / f"gw{gw}.json"
        previous = json.loads(path.read_text()) if path.exists() else None
        # Backfill missing weeks once. Recheck the two newest for corrections.
        if previous and (gw not in checked[-2:] or (not local and at[11:13] != "00")):
            continue
        if local:
            raw_file = RAW / f"live_inputs/results/gw{gw}.json.gz"
            if not raw_file.exists():
                continue
            raw = read_snapshot(raw_file)
            checked_at = datetime.fromtimestamp(raw_file.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            raw = request(f"event/{gw}/live")
            checked_at = pub.utc()
        saved = pub.checked_outcomes(bootstrap, fixtures, gw, json.loads(raw), keys, checked_at,
                                     digest(raw), previous)
        if saved != previous:
            updates[path] = saved
    # A failed request cannot replace part of a known-good snapshot.
    for path, value in updates.items():
        write(path, value)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="use existing local API snapshots")
    args = parser.parse_args()
    update(pub.read_csv(ROOT / "forecasts/archive.csv"), local=args.local)
