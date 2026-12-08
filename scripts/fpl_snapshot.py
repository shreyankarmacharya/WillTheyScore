#!/usr/bin/env python3
"""Save timestamped snapshots of the official FPL API.

Why: there is no free archive of pre-match team news (injury status,
chance_of_playing, news text). Snapshotting bootstrap-static before every
deadline builds our own point-in-time record, so future backtests can use it.

Each run writes (gzip, UTC timestamps in filenames):
    data/raw/fpl_snapshots/YYYY/MM/DD/<YYYYMMDDTHHMMSSZ>_<endpoint>.json.gz
and appends one line per file to data/raw/fpl_snapshots/manifest.jsonl.

Scheduling: meant to be run hourly (see scripts/launchd/). The script decides
itself whether a snapshot is due, so hourly runs stay cheap:
  * at least one snapshot every ~23h (daily baseline)
  * every 3h when a deadline is within 36h or a match kicked off/kicks off within 12h
  * every ~50 min in the 3h before a gameweek deadline
Use --force to snapshot regardless.

Exit code is non-zero if any endpoint fails, so failures show up in logs.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "raw" / "fpl_snapshots"
MANIFEST = OUT_DIR / "manifest.jsonl"

BASE = "https://fantasy.premierleague.com/api/"
ENDPOINTS = ["bootstrap-static/", "fixtures/", "event-status/"]
HEADERS = {"User-Agent": "WillTheyScore-snapshotter/0.2 (non-commercial research)"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def fetch(endpoint: str, retries: int = 3) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            r = requests.get(BASE + endpoint, headers=HEADERS, timeout=30)
            r.raise_for_status()
            json.loads(r.content)  # validate it is JSON (FPL serves HTML during updates)
            return r.content
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{endpoint}: {last_err}")


def last_snapshot_time() -> datetime | None:
    if not MANIFEST.exists():
        return None
    last = None
    with MANIFEST.open() as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("endpoint") == "bootstrap-static/" and rec.get("ok"):
                last = rec["fetched_at"]
    return parse_ts(last)


def snapshot_due(now: datetime, bootstrap: dict, fixtures: list) -> tuple[bool, str]:
    last = last_snapshot_time()
    if last is None:
        return True, "first snapshot"
    age = now - last

    deadlines = [parse_ts(e["deadline_time"]) for e in bootstrap.get("events", [])]
    upcoming = [d for d in deadlines if d and d > now]
    next_deadline = min(upcoming) if upcoming else None
    kickoffs = [parse_ts(f.get("kickoff_time")) for f in fixtures]
    near_match = any(k and abs(k - now) <= timedelta(hours=12) for k in kickoffs)

    if next_deadline and next_deadline - now <= timedelta(hours=3) and age >= timedelta(minutes=50):
        return True, f"pre-deadline window (deadline {next_deadline.isoformat()})"
    if ((next_deadline and next_deadline - now <= timedelta(hours=36)) or near_match) and age >= timedelta(hours=3):
        return True, "matchday / deadline-day cadence"
    if age >= timedelta(hours=23):
        return True, "daily baseline"
    return False, f"not due (last snapshot {age} ago)"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="snapshot even if not due")
    args = ap.parse_args()

    now = utcnow()
    # Fetch the two small/medium endpoints first; they drive the "is it due" logic.
    try:
        raw = {ep: fetch(ep) for ep in ENDPOINTS}
    except RuntimeError as e:
        print(f"[{now.isoformat()}] FETCH FAILED: {e}", file=sys.stderr)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        with MANIFEST.open("a") as f:
            f.write(json.dumps({"fetched_at": now.isoformat(), "ok": False, "error": str(e)}) + "\n")
        return 1

    bootstrap = json.loads(raw["bootstrap-static/"])
    fixtures = json.loads(raw["fixtures/"])
    due, reason = (True, "forced") if args.force else snapshot_due(now, bootstrap, fixtures)
    if not due:
        print(f"[{now.isoformat()}] skip: {reason}")
        return 0

    current = next((e["id"] for e in bootstrap["events"] if e.get("is_current")), None)
    nxt = next((e for e in bootstrap["events"] if e.get("is_next")), None)

    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    day_dir = OUT_DIR / now.strftime("%Y/%m/%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    with MANIFEST.open("a") as man:
        for ep, content in raw.items():
            name = f"{stamp}_{ep.strip('/').replace('/', '_')}.json.gz"
            path = day_dir / name
            with gzip.open(path, "wb", compresslevel=9) as gz:
                gz.write(content)
            man.write(json.dumps({
                "fetched_at": now.isoformat(),
                "endpoint": ep,
                "path": str(path.relative_to(ROOT)),
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                "current_event": current,
                "next_event": nxt["id"] if nxt else None,
                "next_deadline": nxt["deadline_time"] if nxt else None,
                "reason": reason,
                "ok": True,
            }) + "\n")
    print(f"[{now.isoformat()}] saved {len(raw)} files to {day_dir.relative_to(ROOT)} ({reason})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
