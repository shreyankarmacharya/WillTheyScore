#!/usr/bin/env python3
"""Audit the vaastav FPL archive (data/raw/fpl_archive/<season>/).

Prints a per-season coverage table, writes:
    data/processed/fpl_player_fixture.parquet   (one row per player-fixture, all seasons)
    data/processed/audit_fpl.md                  (summary tables)
and exits non-zero ("fails loudly") if any hard check fails:
    * a required column is missing
    * a merged_gw element id does not join to players_raw (-> persistent `code`)
    * duplicate (element, fixture) rows
    * a player's team cannot be derived from the fixture
    * player goals + opponent own goals do not reconcile with the final score

Ordering is always by kickoff_time, never by GW.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "data" / "raw" / "fpl_archive"
# Rows for finished GWs the vaastav archive has not published yet, fetched from the FPL
# API element-summary/{id} by scripts/live_forecast.py (same columns + `code`).
GAPFILL = ROOT / "data" / "raw" / "fpl_gapfill"
OUT = ROOT / "data" / "processed"

SEASONS = [f"{y}-{str(y + 1)[2:]}" for y in range(2016, 2027)]
COMPLETE_SEASONS = SEASONS[:-1]  # 2026-27 is in progress
REQUIRED = ["element", "fixture", "goals_scored", "own_goals", "minutes", "kickoff_time",
            "was_home", "opponent_team", "team_h_score", "team_a_score", "round"]
OPTIONAL = ["position", "team", "starts", "expected_goals", "expected_assists", "xP"]
POS_MAP = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"  FAIL: {msg}")


def read_csv(path: Path) -> pd.DataFrame:
    try:
        return pd.read_csv(path, encoding="utf-8", low_memory=False)
    except UnicodeDecodeError:
        return pd.read_csv(path, encoding="latin-1", low_memory=False)


def derive_team(df: pd.DataFrame) -> pd.Series:
    """Player's team id = the team in the fixture that is not their opponent.

    Works for every season (old merged_gw files have no team column), and
    handles mid-season transfers correctly, unlike players_raw.team (end-of-season).
    """
    teams = df.groupby("fixture")["opponent_team"].agg(lambda s: tuple(sorted(set(s))))
    bad = teams[teams.map(len) != 2]
    pair = df["fixture"].map(teams)
    team = [
        (p[0] if p[1] == o else p[1]) if isinstance(p, tuple) and len(p) == 2 else pd.NA
        for p, o in zip(pair, df["opponent_team"])
    ]
    return pd.Series(team, index=df.index, dtype="Int64"), len(bad)


def merge_gapfill(season: str, gw: pd.DataFrame, pr: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Append gap-fill rows, de-duplicated on (player code, fixture); the archive wins."""
    path = GAPFILL / season / "merged_gw_gapfill.csv"
    if not path.exists():
        return gw, 0
    gap = read_csv(path)
    if gap.empty:
        return gw, 0
    arch_code = gw["element"].map(pr.set_index("id")["code"])
    have = set(zip(arch_code, gw["fixture"]))
    keep = [(c, f) not in have for c, f in zip(gap["code"], gap["fixture"])]
    gap = gap[keep]
    gap = gap.drop_duplicates(["code", "fixture"], keep="last")
    print(f"  gap-fill: +{len(gap)} rows (rounds {sorted(gap['round'].unique().tolist())}) from {path.name}")
    return pd.concat([gw, gap[[c for c in gap.columns if c in gw.columns or c == "code"]]],
                     ignore_index=True), len(gap)


def audit_season(season: str) -> tuple[pd.DataFrame | None, dict]:
    print(f"== {season}")
    sdir = ARCHIVE / season
    gw = read_csv(sdir / "merged_gw.csv")
    pr = read_csv(sdir / "players_raw.csv")
    r: dict = {"season": season, "rows_raw": len(gw)}
    gw, r["gapfilled_rows"] = merge_gapfill(season, gw, pr)

    missing = [c for c in REQUIRED if c not in gw.columns]
    if missing:
        fail(f"{season}: missing required columns {missing}")
        return None, r
    for c in OPTIONAL:
        r[f"has_{c}"] = c in gw.columns

    gw["kickoff_time"] = pd.to_datetime(gw["kickoff_time"], utc=True, errors="coerce")
    gw["was_home"] = gw["was_home"].astype(str).str.lower().isin(["true", "1"])
    r["null_kickoff"] = int(gw["kickoff_time"].isna().sum())

    # --- persistent player code via players_raw ---
    code_map = pr.set_index("id")["code"]
    mapped = gw["element"].map(code_map)
    if "code" in gw.columns:  # gap-fill rows carry their own code (players_raw may lag)
        own = pd.to_numeric(gw["code"], errors="coerce")
        clash = mapped.notna() & own.notna() & (mapped != own)
        if clash.any():
            fail(f"{season}: {int(clash.sum())} gap-fill rows whose code disagrees with players_raw")
        mapped = mapped.fillna(own)
    gw["code"] = mapped.astype("Int64")
    unjoined = int(gw["code"].isna().sum())
    r["code_join_pct"] = 100 * (1 - unjoined / len(gw))
    if unjoined:
        fail(f"{season}: {unjoined} rows do not join players_raw on element id")

    # --- position: per-row column if present, else players_raw element_type ---
    if "position" in gw.columns:
        r["position_source"] = "merged_gw"
    else:
        gw["position"] = gw["element"].map(pr.set_index("id")["element_type"]).map(POS_MAP)
        r["position_source"] = "players_raw"

    # --- duplicates (cleaned BEFORE anything else is computed) ---
    # (a) exact duplicate rows (e.g. 2025-26 element 100) -> drop
    exact = gw.duplicated(keep="first")
    r["dropped_exact_dups"] = int(exact.sum())
    gw = gw[~exact].copy()
    # (b) postponed-fixture placeholders (e.g. 2019-20 fixture 275: 0-minute row in the
    #     original GW + real row in the rescheduled GW) -> keep the latest-round row,
    #     but only if every dropped row is a 0-minute placeholder
    gw = gw.sort_values(["element", "fixture", "round"])
    placeholder = gw.duplicated(["element", "fixture"], keep="last")
    if (gw.loc[placeholder, "minutes"] > 0).any():
        fail(f"{season}: (element, fixture) duplicates that are not 0-minute placeholders")
    r["dropped_postponed_placeholders"] = int(placeholder.sum())
    gw = gw[~placeholder].copy()
    dups = int(gw.duplicated(["element", "fixture"]).sum())
    r["dup_element_fixture_after_clean"] = dups
    if dups:
        fail(f"{season}: {dups} duplicate (element, fixture) rows remain after cleaning")

    # --- xG / starts coverage: FPL backfills 0 (not null) for rounds before it
    #     published these fields (2022-23 GW1-15). Mask such rounds to NA. ---
    for c in ("expected_goals", "expected_assists", "starts"):
        if c in gw.columns:
            gw[c] = pd.to_numeric(gw[c], errors="coerce")
    if "expected_goals" in gw.columns:
        played = gw[gw["minutes"] > 0].groupby("round")[["expected_goals", "starts"]].sum()
        dead = played[(played["expected_goals"] == 0) & (played["starts"] == 0)].index
        gw.loc[gw["round"].isin(dead), ["expected_goals", "expected_assists", "starts"]] = pd.NA
        live = played.index.difference(dead)
        r["xg_starts_first_round"] = int(live.min()) if len(live) else None
        r["xg_starts_rounds_masked"] = len(dead)

    # --- team id derived from fixture ---
    gw["team_id"], n_bad_fix = derive_team(gw)
    r["fixtures_without_2_teams"] = n_bad_fix
    n_no_team = int(gw["team_id"].isna().sum())
    if n_no_team:
        fail(f"{season}: {n_no_team} rows where team cannot be derived ({n_bad_fix} fixtures)")

    r["rows_clean"] = len(gw)
    r["max_round"] = int(gw["round"].max())

    # --- fixtures ---
    r["fixtures"] = gw["fixture"].nunique()
    if season in COMPLETE_SEASONS and r["fixtures"] != 380:
        fail(f"{season}: {r['fixtures']} distinct fixtures (expected 380)")
    gw_per_el = gw.groupby(["element", "round"]).size()
    r["double_gw_player_rows"] = int((gw_per_el > 1).sum())
    # GW order vs kickoff order disagreement (postponements): fixtures whose round is
    # lower than a fixture that kicked off earlier
    fx = gw.drop_duplicates("fixture")[["fixture", "round", "kickoff_time"]].sort_values("kickoff_time")
    r["fixtures_out_of_gw_order"] = int((fx["round"] < fx["round"].cummax()).sum())

    # --- goal reconciliation per fixture & side ---
    side = gw.groupby(["fixture", "was_home"]).agg(g=("goals_scored", "sum"), og=("own_goals", "sum"))
    side = side.unstack("was_home").fillna(0)
    score = gw.drop_duplicates("fixture").set_index("fixture")[["team_h_score", "team_a_score"]]
    score = score.reindex(side.index)
    home_goals = side[("g", True)] + side[("og", False)]
    away_goals = side[("g", False)] + side[("og", True)]
    ok = (home_goals == score["team_h_score"]) & (away_goals == score["team_a_score"])
    played = score["team_h_score"].notna()
    r["goal_reconcile_pct"] = 100 * ok[played].mean()
    n_bad = int((~ok[played]).sum())
    if n_bad:
        fail(f"{season}: {n_bad} fixtures where player goals + opp own goals != final score "
             f"(e.g. {list(ok[played][~ok[played]].index[:5])})")

    # --- MID/FWD base rates ---
    mf = gw[gw["position"].isin(["MID", "FWD"])]
    app = mf[mf["minutes"] > 0]
    r["midfwd_rows"] = len(mf)
    r["midfwd_appeared_pct"] = 100 * len(app) / len(mf)
    r["usable_rows"] = len(app)
    r["p_goal_all"] = 100 * (mf["goals_scored"] > 0).mean()
    r["p_goal_appeared"] = 100 * (app["goals_scored"] > 0).mean()
    if "starts" in gw.columns:
        app_s = app[app["starts"].notna()]
        r["usable_rows_with_xg"] = len(app_s)
        st = app_s[app_s["starts"] == 1]
        sub = app_s[app_s["starts"] == 0]
        r["p_goal_starter"] = 100 * (st["goals_scored"] > 0).mean()
        r["p_goal_sub"] = 100 * (sub["goals_scored"] > 0).mean()
        r["starter_share_of_apps"] = 100 * len(st) / len(app_s)
    if "expected_goals" in gw.columns:
        xg = app["expected_goals"]
        r["xg_null_pct_appeared"] = 100 * xg.isna().mean()
        r["goals_over_xg_midfwd"] = app.loc[xg.notna(), "goals_scored"].sum() / xg.sum()

    # --- final tidy frame ---
    keep = ["element", "code", "name", "position", "team_id", "fixture", "round", "kickoff_time",
            "was_home", "opponent_team", "minutes", "goals_scored", "own_goals", "assists",
            "team_h_score", "team_a_score", "starts", "expected_goals", "expected_assists"]
    tidy = gw[[c for c in keep if c in gw.columns]].copy()
    tidy.insert(0, "season", season)
    for c in ("starts", "expected_goals", "expected_assists"):
        if c not in tidy.columns:
            tidy[c] = pd.NA
        tidy[c] = pd.to_numeric(tidy[c], errors="coerce")
    tidy["name"] = tidy["name"].astype(str).str.replace("_", " ").str.replace(r"\s\d+$", "", regex=True)
    return tidy, r


def cross_season_codes(all_rows: pd.DataFrame) -> pd.DataFrame:
    """How many players (by code) carry over season-to-season; ids are reset each season."""
    by = all_rows.groupby("season")["code"].apply(lambda s: set(s.dropna()))
    out = []
    for a, b in zip(SEASONS, SEASONS[1:]):
        if a in by and b in by:
            inter = len(by[a] & by[b])
            out.append({"from": a, "to": b, "players_from": len(by[a]), "carried_over": inter,
                        "pct_of_to": round(100 * inter / len(by[b]), 1)})
    return pd.DataFrame(out)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    frames, rows = [], []
    for s in SEASONS:
        t, r = audit_season(s)
        rows.append(r)
        if t is not None:
            frames.append(t)
    summary = pd.DataFrame(rows).set_index("season")
    all_rows = pd.concat(frames, ignore_index=True).sort_values(["kickoff_time", "fixture", "element"])

    # A code must not map to two different players within a season
    multi = all_rows.groupby(["season", "code"])["element"].nunique()
    if (multi > 1).any():
        fail(f"code maps to >1 element within a season: {multi[multi > 1].head().to_dict()}")
    xs = cross_season_codes(all_rows)

    all_rows.to_parquet(OUT / "fpl_player_fixture.parquet", index=False)

    pd.set_option("display.width", 250, "display.max_columns", 50)
    fmt = summary.copy()
    for c in fmt.columns:
        if fmt[c].dtype == float:
            fmt[c] = fmt[c].round(2)
    print("\n### Per-season coverage\n")
    print(fmt.T.to_string())
    print("\n### Cross-season player carry-over (by persistent `code`)\n")
    print(xs.to_string(index=False))

    with open(OUT / "audit_fpl.md", "w") as f:
        f.write("### Per-season coverage\n\n")
        f.write(fmt.T.to_markdown())
        f.write("\n\n### Cross-season carry-over (by `code`)\n\n")
        f.write(xs.to_markdown(index=False))
        f.write("\n")

    print(f"\nwrote {len(all_rows):,} rows -> {OUT / 'fpl_player_fixture.parquet'}")
    if failures:
        print(f"\n{len(failures)} HARD CHECK FAILURE(S):", file=sys.stderr)
        for m in failures:
            print(f"  - {m}", file=sys.stderr)
        return 1
    print("\nall hard checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
