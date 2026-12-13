#!/usr/bin/env python3
"""Check that football-data.co.uk EPL results join to FPL fixtures.

Join key: (season, home team, away team) — unique within a season.
Checks per season: every football-data match maps to exactly one FPL fixture,
full-time scores agree, and the match date agrees (football-data uses UK local
date; FPL kickoff_time is UTC, so allow +/-1 day). Exits non-zero on any mismatch.

Requires data/processed/fpl_player_fixture.parquet (run audit_fpl_archive.py first).
Writes data/processed/team_fixtures.parquet: one row per fixture with FPL ids,
football-data team names, scores and (2026-27+) football-data match xG.
Live-season matches football-data has not published yet are added with FPL's score and
no shot figures, so team strength keeps up. Odds columns are deliberately dropped.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "data" / "raw" / "fpl_archive"
FD = ROOT / "data" / "raw" / "football_data"
PROC = ROOT / "data" / "processed"
LIVE_SEASON = "2026-27"

# FPL short name -> football-data.co.uk name (identity when absent)
NAME_FIX = {"Man Utd": "Man United", "Spurs": "Tottenham", "Sheffield Utd": "Sheffield United",
            "Coventry City": "Coventry", "Hull City": "Hull", "Ipswich Town": "Ipswich"}


def fpl_team_names() -> pd.DataFrame:
    m = pd.read_csv(ARCHIVE / "master_team_list.csv")
    m = m[m["season"] != "season"]
    frames = [m.rename(columns={"team": "team_id"})]
    have = set(m["season"])
    for d in sorted(ARCHIVE.glob("20*")):
        if d.name not in have and (d / "teams.csv").exists():
            t = pd.read_csv(d / "teams.csv")[["id", "name"]]
            frames.append(t.rename(columns={"id": "team_id", "name": "team_name"}).assign(season=d.name))
    out = pd.concat(frames, ignore_index=True)
    out["team_id"] = out["team_id"].astype(int)
    out["fd_name"] = out["team_name"].map(lambda n: NAME_FIX.get(n, n))
    return out[["season", "team_id", "team_name", "fd_name"]]


def scores_from_fpl(fpl: pd.DataFrame, joined: pd.DataFrame) -> pd.DataFrame:
    """Live-season results that FPL has and football-data does not (no shot figures)."""
    have = set(joined.loc[joined["season"] == LIVE_SEASON, "fixture"].astype(int))
    new = fpl[(fpl["season"] == LIVE_SEASON) & fpl["h"].notna() & fpl["HomeTeam"].notna()
              & fpl["AwayTeam"].notna() & ~fpl["fixture"].isin(have)]
    return new.rename(columns={"h": "FTHG", "a": "FTAG"})[
        ["season", "fixture", "kickoff_time", "home_id", "away_id", "HomeTeam", "AwayTeam", "FTHG", "FTAG"]]


def main() -> int:
    rows = pd.read_parquet(PROC / "fpl_player_fixture.parquet")
    names = fpl_team_names()
    home = rows[rows["was_home"]].groupby(["season", "fixture"]).agg(
        home_id=("team_id", "first"), away_id=("opponent_team", "first"),
        kickoff_time=("kickoff_time", "first"), h=("team_h_score", "first"), a=("team_a_score", "first"),
    ).reset_index()
    nm = names.set_index(["season", "team_id"])["fd_name"]
    home["HomeTeam"] = [nm.get((s, i)) for s, i in zip(home["season"], home["home_id"])]
    home["AwayTeam"] = [nm.get((s, i)) for s, i in zip(home["season"], home["away_id"])]

    required = {f"E0_{s[2:4]}{s[5:]}.csv" for s in rows["season"].unique() if s != LIVE_SEASON}
    missing = sorted(name for name in required if not (FD / name).is_file())
    if missing:
        print("Missing cached historical Football-Data inputs:", *missing, file=sys.stderr)
        return 1

    failures, report, joined = [], [], []
    for f in sorted(FD.glob("E0_*.csv")):
        y = f.stem.split("_")[1]
        season = f"20{y[:2]}-{y[2:]}"
        fd = pd.read_csv(f, encoding="utf-8-sig").dropna(subset=["HomeTeam"]).copy()
        fd["date"] = pd.to_datetime(fd["Date"], dayfirst=True, format="mixed")
        fpl = home[home["season"] == season]
        unknown = sorted(set(fd["HomeTeam"]) - set(fpl["HomeTeam"].dropna()))
        j = fd.merge(fpl, on=["HomeTeam", "AwayTeam"], how="left", indicator=True)
        # In the live season the FPL archive lags football-data by a gameweek or so:
        # matches played after the archive's last kickoff are "pending", not errors.
        last_fpl = fpl["kickoff_time"].max().tz_convert("Europe/London").tz_localize(None).normalize()
        # Fixtures arrive one at a time in the live season, so a recent one can still be missing.
        slack = pd.Timedelta(days=3 if season == LIVE_SEASON else 0)
        is_pending = (j["_merge"] != "both") & (j["date"] > last_fpl - slack)
        pending = int(is_pending.sum())
        unmatched = int(((j["_merge"] != "both") & ~is_pending).sum())
        dup = int(j.duplicated(["HomeTeam", "AwayTeam"]).sum())
        m = j[j["_merge"] == "both"].copy()
        score_bad = int(((m["FTHG"] != m["h"]) | (m["FTAG"] != m["a"])).sum())
        ko_date = m["kickoff_time"].dt.tz_convert("Europe/London").dt.tz_localize(None).dt.normalize()
        date_bad = int(((ko_date - m["date"]).abs() > pd.Timedelta(days=1)).sum())
        has_xg = "HxG" in fd.columns and fd["HxG"].notna().any()
        report.append({"season": season, "fd_matches": len(fd), "fpl_fixtures": len(fpl),
                       "matched": len(m), "pending_in_fpl_archive": pending, "unmatched": unmatched, "dup_keys": dup,
                       "score_mismatch": score_bad, "date_mismatch_gt1d": date_bad,
                       "fd_has_match_xG": has_xg})
        for cond, msg in [(unknown, f"unmapped team names {unknown}"), (unmatched, f"{unmatched} unmatched"),
                          (dup, f"{dup} duplicate keys"), (score_bad, f"{score_bad} score mismatches"),
                          (date_bad, f"{date_bad} date mismatches")]:
            if cond:
                failures.append(f"{season}: {msg}")
        keep = ["season", "fixture", "kickoff_time", "home_id", "away_id", "HomeTeam", "AwayTeam", "FTHG", "FTAG"]
        keep += [c for c in ("HxG", "AxG", "HS", "AS", "HST", "AST") if c in m.columns]
        joined.append(m[keep])

    rep = pd.DataFrame(report)
    print(rep.to_string(index=False))
    out = pd.concat(joined, ignore_index=True)
    extra = scores_from_fpl(home, out)
    if len(extra):
        print(f"\n{len(extra)} {LIVE_SEASON} scores taken from FPL (not yet in football-data)")
        out = pd.concat([out, extra], ignore_index=True)
    out = out.sort_values("kickoff_time")
    out.to_parquet(PROC / "team_fixtures.parquet", index=False)
    with open(PROC / "audit_football_data.md", "w") as fh:
        fh.write(rep.to_markdown(index=False) + "\n")
    print(f"\nwrote {len(out):,} fixtures -> {PROC / 'team_fixtures.parquet'}")
    if failures:
        print("\nHARD CHECK FAILURES:", *failures, sep="\n  - ", file=sys.stderr)
        return 1
    print("all joins OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
