#!/usr/bin/env python3
"""Download the raw inputs that are reproducible (git-ignored under data/raw/).

    .venv/bin/python scripts/fetch_raw.py            # live season only (2026-27), if stale
    .venv/bin/python scripts/fetch_raw.py --all      # every season (fresh clone / GitHub Actions)

Sources (see README "Attribution"):
  * vaastav/Fantasy-Premier-League: data/<season>/{gws/merged_gw.csv, players_raw.csv,
    fixtures.csv, teams.csv} and data/master_team_list.csv
  * football-data.co.uk: cache only, pending source permission review

Polite by design: a generic User-Agent, one request at a time with a pause, and
conditional GETs (ETag / Last-Modified stored in data/raw/.fetch_cache.json), so an
unchanged file costs a 304. Completed seasons are downloaded once and never again
unless --refresh-complete is passed.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
ARCHIVE = RAW / "fpl_archive"
FD = RAW / "football_data"
CACHE = RAW / ".fetch_cache.json"

UA = "WillTheyScore/0.2 (non-commercial research; python-requests)"
VAASTAV = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/"
SEASONS = [f"{y}-{str(y + 1)[2:]}" for y in range(2016, 2027)]
LIVE = SEASONS[-1]
PAUSE_S = 1.0

# Files vaastav publishes per season (older seasons lack some; a 404 there is fine).
SEASON_FILES = {"merged_gw.csv": "gws/merged_gw.csv", "players_raw.csv": "players_raw.csv",
                "fixtures.csv": "fixtures.csv", "teams.csv": "teams.csv"}
OPTIONAL_BEFORE = {"fixtures.csv": "2018-19", "teams.csv": "2019-20"}


def _load_cache() -> dict:
    return json.loads(CACHE.read_text()) if CACHE.exists() else {}


def _save_cache(c: dict) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(c, indent=1, sort_keys=True))


def get(sess: requests.Session, url: str, dest: Path, cache: dict, optional: bool = False) -> str:
    """Conditional GET into dest. Returns 'new', 'unchanged', or 'missing'."""
    h = {}
    meta = cache.get(url, {})
    if dest.exists():
        if meta.get("etag"):
            h["If-None-Match"] = meta["etag"]
        if meta.get("last_modified"):
            h["If-Modified-Since"] = meta["last_modified"]
    r = sess.get(url, headers=h, timeout=60)
    time.sleep(PAUSE_S)
    if r.status_code == 304:
        return "unchanged"
    if r.status_code == 404 and optional:
        return "missing"
    r.raise_for_status()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(r.content)
    tmp.replace(dest)
    cache[url] = {"etag": r.headers.get("ETag"), "last_modified": r.headers.get("Last-Modified"),
                  "bytes": len(r.content), "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    return "new"


def fetch(seasons: list[str], refresh_complete: bool = False, verbose: bool = True) -> dict:
    sess = requests.Session()
    sess.headers["User-Agent"] = UA
    cache = _load_cache()
    status = {}
    try:
        dest = ARCHIVE / "master_team_list.csv"
        if not dest.exists() or refresh_complete:
            status["master_team_list.csv"] = get(sess, VAASTAV + "master_team_list.csv", dest, cache)
        for s in seasons:
            live = s == LIVE
            for fname, rel in SEASON_FILES.items():
                dest = ARCHIVE / s / fname
                if dest.exists() and not live and not refresh_complete:
                    continue
                optional = s < OPTIONAL_BEFORE.get(fname, "0")
                status[f"{s}/{fname}"] = get(sess, VAASTAV + f"{s}/{rel}", dest, cache, optional)
            yy = s[2:4] + s[5:7]
            dest = FD / f"E0_{yy}.csv"
            # A conditional GET still contacts the provider. Retain audited local files
            # without sending provider requests from hourly jobs or fresh checkouts.
            status[dest.name] = "cached" if dest.is_file() else "missing (cache only)"
    finally:
        _save_cache(cache)
    if verbose:
        for k, v in status.items():
            print(f"  {k}: {v}")
    return status


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--all", action="store_true", help="every season, not only the live one")
    ap.add_argument("--refresh-complete", action="store_true", help="re-check completed seasons too")
    a = ap.parse_args()
    fetch(SEASONS if a.all else [LIVE], a.refresh_complete)
    return 0


if __name__ == "__main__":
    sys.exit(main())
