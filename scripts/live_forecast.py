#!/usr/bin/env python3
"""Live forecast job: issue P(score | plays) for every MID/FWD, horizons 1-3, before the next deadline.

    .venv/bin/python scripts/live_forecast.py              # full run, appends to forecasts/archive.csv
    .venv/bin/python scripts/live_forecast.py --dry-run    # everything except the append

Steps (each one refuses loudly rather than forecasting on incomplete data):
  1. Refresh the live-season raw files (vaastav archive; football-data is cache-only).
  2. Fetch FPL bootstrap-static + fixtures now; save them gzipped under data/raw/live_inputs/.
  3. Gap-fill: every *finished* fixture not yet in the vaastav archive is fetched from FPL
     element-summary/{id}, without waiting for the rest of its gameweek, converted to the
     archive's merged_gw.csv columns (+ `code`) and written to
     data/raw/fpl_gapfill/<season>/merged_gw_gapfill.csv. audit_fpl_archive.py merges it,
     de-duplicated on (code, fixture) with the archive winning. A fixture whose player rows
     do not yet add up to the score waits for a later run, unless its gameweek has been
     data-checked. A player's response is fetched again when their team finishes another
     fixture or FPL checks one; requests go one at a time with a pause, generic UA.
  4. Re-run both audits (hard checks incl. goal reconciliation). REFUSE if any fails or if
     a finished fixture is still missing from the player table. Scores come from FPL when
     football-data.co.uk is behind; only its shots on target then lag.
  5. Build features, issued at the next FPL deadline, from rows
     with kickoff < deadline only (asserted again here).
  6. Load the saved model (base model + RL agent; see live_card.py). The agent replays the
     2026-27 season so far (decisions at each past GW deadline, using only appearances with
     kickoff < deadline) and then decides once more at the next deadline. Published
     p = sigmoid(logit(p_base) + b). APPEND to forecasts/archive.csv; rows are never edited.
     If the new predictions equal the latest ones already issued for this deadline (same
     model, same rows, same p), nothing is appended (inputs unchanged).
  7. One provenance line per run in forecasts/runs.jsonl, including which gameweek's
     results the forecast used (data_through_gw).

Archive columns: issued_at (UTC, when this run issued), deadline (the next FPL deadline at
issue time = the deadline the forecast is "before"), gw (target gameweek), horizon (gw -
next gw + 1), code (persistent player id), element (2026-27 FPL id), fixture (FPL fixture
id), p (published), p_base (base model), b (RL offset on the logit scale), model_version.
Earlier rows carry earlier model_version values; rows with p1.* have p = p_base and b = 0.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import io
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_football_data  # noqa: E402
import audit_fpl_archive  # noqa: E402
import features as F  # noqa: E402
import fetch_raw  # noqa: E402
import publication  # noqa: E402
from live_card import LIVE_MODEL_VERSION, LiveCard, Refuse  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LIVE_SEASON = publication.SEASON
FPL = "https://fantasy.premierleague.com/api/"
UA = fetch_raw.UA
PAUSE_S = 0.6
RAW = ROOT / "data" / "raw"
LIVE_INPUTS = RAW / "live_inputs"
ES_CACHE = RAW / "fpl_element_summary"
GAPFILL = audit_fpl_archive.GAPFILL / LIVE_SEASON / "merged_gw_gapfill.csv"
FORECASTS = ROOT / "forecasts"
ARCHIVE = FORECASTS / "archive.csv"
RUNS = FORECASTS / "runs.jsonl"
LOGS = ROOT / "logs"

ARCHIVE_COLS = ["issued_at", "deadline", "gw", "horizon", "code", "element", "fixture",
                "p", "p_base", "b", "model_version"]
POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ts(s) -> pd.Timestamp:
    return pd.Timestamp(s).tz_convert("UTC") if pd.Timestamp(s).tzinfo else pd.Timestamp(s, tz="UTC")


# ----------------------------------------------------------------------------
# FPL API
# ----------------------------------------------------------------------------

def fpl_session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    return s


def fpl_get(sess: requests.Session, ep: str, retries: int = 4) -> bytes:
    err = None
    for k in range(retries):
        try:
            r = sess.get(FPL + ep, timeout=30)
            r.raise_for_status()
            json.loads(r.content)  # FPL serves an HTML page while it updates
            time.sleep(PAUSE_S)
            return r.content
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(5 * (k + 1))
    raise RuntimeError(f"FPL {ep}: {err}")


def fetch_live_state(sess, now: datetime) -> tuple[dict, list, dict]:
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    d = LIVE_INPUTS / now.strftime("%Y/%m/%d")
    d.mkdir(parents=True, exist_ok=True)
    prov = {}
    out = {}
    for ep in ("bootstrap-static/", "fixtures/"):
        raw = fpl_get(sess, ep)
        name = ep.strip("/")
        path = d / f"{stamp}_{name}.json.gz"
        with gzip.open(path, "wb", compresslevel=9) as gz:
            gz.write(raw)
        prov[name] = {"path": str(path.relative_to(ROOT)), "sha256": hashlib.sha256(raw).hexdigest()}
        out[name] = json.loads(raw)
    return out["bootstrap-static"], out["fixtures"], prov


def checked_gws(bootstrap: dict) -> set[int]:
    return {e["id"] for e in bootstrap["events"] if e["finished"] and e["data_checked"]}


def next_event(bootstrap: dict, now: datetime) -> dict:
    up = [e for e in bootstrap["events"] if ts(e["deadline_time"]) > now]
    if not up:
        raise Refuse("no upcoming deadline in bootstrap-static (season over?)")
    return min(up, key=lambda e: ts(e["deadline_time"]))


# ----------------------------------------------------------------------------
# Gap-fill
# ----------------------------------------------------------------------------

def finished_fixture_ids(fixtures: list) -> set[int]:
    return {f["id"] for f in fixtures if f.get("event") and f.get("finished")}


def data_through(fixtures: list, used: set[int]) -> tuple[int, int]:
    """The last gameweek whose results are all in, and how many later fixtures are also in."""
    through = 0
    for gw in range(1, 39):
        ids = {f["id"] for f in fixtures if f.get("event") == gw}
        if not ids or not ids <= used:
            break
        through = gw
    extra = sum(1 for f in fixtures if f["id"] in used and f["event"] > through)
    return through, extra


def archive_fixture_ids() -> tuple[set[int], int]:
    g = pd.read_csv(audit_fpl_archive.ARCHIVE / LIVE_SEASON / "merged_gw.csv", usecols=["fixture", "round"])
    return set(g["fixture"].astype(int)), int(g["round"].max())


def cache_state(team: int, need: list, checked: set[int]) -> str:
    """Changes when the team has another finished fixture, or FPL checks one."""
    mine = [f for f in need if team in (f["team_h"], f["team_a"])]
    return f"{len(mine)}f{sum(f['event'] in checked for f in mine)}c"


def element_summary(sess, el_id: int, state: str, cache_dir: Path) -> tuple[dict, bool]:
    path = cache_dir / f"{el_id}_{state}.json.gz"
    if path.exists():
        return json.load(gzip.open(path)), False
    raw = fpl_get(sess, f"element-summary/{el_id}/")
    cache_dir.mkdir(parents=True, exist_ok=True)
    for old in cache_dir.glob(f"{el_id}_*.json.gz"):
        old.unlink()
    with gzip.open(path, "wb") as gz:
        gz.write(raw)
    return json.loads(raw), True


def adds_up(rows: pd.DataFrame, fixture: dict) -> bool:
    """Both sides have enough minutes on record, and the players' goals give the score."""
    if rows.empty:
        return False
    home = rows["was_home"].astype(bool)
    for side, other, score in ((home, ~home, "team_h_score"), (~home, home, "team_a_score")):
        goals = rows.loc[side, "goals_scored"].sum() + rows.loc[other, "own_goals"].sum()
        if rows.loc[side, "minutes"].sum() < 700 or goals != fixture[score]:
            return False
    return True


def to_archive_rows(hist: list[dict], el: dict, team_names: dict) -> list[dict]:
    """element-summary history rows -> vaastav merged_gw.csv columns (+ code)."""
    rows = []
    for h in hist:
        r = dict(h)
        r["name"] = f"{el['first_name']} {el['second_name']}".strip()
        r["position"] = POS[el["element_type"]]
        r["team"] = team_names[el["team"]]
        r["xP"] = np.nan  # never loaded (leaky); kept so columns match the archive
        r["GW"] = h["round"]
        r["code"] = el["code"]
        rows.append(r)
    return rows


def gapfill(sess, bootstrap: dict, fixtures: list, log) -> dict:
    checked = checked_gws(bootstrap)
    done = finished_fixture_ids(fixtures)
    have, arch_max = archive_fixture_ids()
    need = [f for f in fixtures if f["id"] in done - have]
    info = {"archive_max_round": arch_max, "latest_finished_gw": max(checked) if checked else None,
            "gapfill_fixtures": len(need), "gapfill_gws": sorted({f["event"] for f in need}),
            "gapfill_rows": 0, "es_requests": 0, "waiting_fixtures": []}
    GAPFILL.parent.mkdir(parents=True, exist_ok=True)
    for old in ES_CACHE.glob(f"{LIVE_SEASON}_gw*"):
        shutil.rmtree(old)  # the earlier cache layout
    if not need:
        if GAPFILL.exists():
            GAPFILL.unlink()  # archive has caught up; nothing to fill
        log(f"gap-fill: archive covers every finished fixture (archive max round {arch_max})")
        return info
    cache_dir = ES_CACHE / LIVE_SEASON
    ids = {f["id"] for f in need}
    team_names = {t["id"]: t["name"] for t in bootstrap["teams"]}
    rows = []
    els = bootstrap["elements"]
    log(f"gap-fill: {len(need)} fixtures in GW {info['gapfill_gws']} missing from archive; "
        f"reading element-summary for {len(els)} players (cache {cache_dir.relative_to(ROOT)})")
    for i, el in enumerate(els):
        es, fetched = element_summary(sess, el["id"], cache_state(el["team"], need, checked), cache_dir)
        info["es_requests"] += int(fetched)
        rows += to_archive_rows([h for h in es.get("history", []) if h["fixture"] in ids], el, team_names)
        if (i + 1) % 100 == 0:
            log(f"  {i + 1}/{len(els)}")
    gap = pd.DataFrame(rows)
    if not gap.empty:
        gap = gap.drop_duplicates(["code", "fixture"], keep="last")
    # FPL can mark a fixture finished before every player's row is up to date.
    waiting = [f for f in need if f["event"] not in checked
               and not adds_up(gap[gap["fixture"] == f["id"]] if not gap.empty else gap, f)]
    if waiting:
        info["waiting_fixtures"] = sorted(f["id"] for f in waiting)
        teams = {t for f in waiting for t in (f["team_h"], f["team_a"])}
        for el in els:
            if el["team"] in teams:
                for stale in cache_dir.glob(f"{el['id']}_*.json.gz"):
                    stale.unlink()
        log(f"gap-fill: player rows not complete yet for fixtures {info['waiting_fixtures']}; left for a later run")
        if not gap.empty:
            gap = gap[~gap["fixture"].isin(info["waiting_fixtures"])]
    if gap.empty:
        if len(waiting) == len(need):
            GAPFILL.unlink(missing_ok=True)
            return info
        raise Refuse(f"gap-fill fetched no rows for fixtures {sorted(ids)}")
    hdr = pd.read_csv(audit_fpl_archive.ARCHIVE / LIVE_SEASON / "merged_gw.csv", nrows=0).columns.tolist()
    cols = [c for c in hdr if c in gap.columns] + ["code"]
    gap[cols].to_csv(GAPFILL, index=False)
    info["gapfill_rows"] = len(gap)
    log(f"gap-fill: wrote {len(gap)} rows -> {GAPFILL.relative_to(ROOT)}")
    return info


# ----------------------------------------------------------------------------
# Audits + completeness
# ----------------------------------------------------------------------------

def run_audits(log) -> None:
    LOGS.mkdir(exist_ok=True)
    buf = io.StringIO()
    audit_fpl_archive.failures.clear()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc1 = audit_fpl_archive.main()
        rc2 = audit_football_data.main() if rc1 == 0 else 1
    (LOGS / "live_forecast_audit.log").write_text(buf.getvalue())
    if rc1 or rc2:
        raise Refuse(f"audit failed (fpl={rc1}, football-data={rc2}); see logs/live_forecast_audit.log")
    log("audits: all hard checks passed")


def check_complete(fixtures: list, waiting: list[int], log) -> dict:
    need = finished_fixture_ids(fixtures) - set(waiting)
    pf = pd.read_parquet(F.PROC / "fpl_player_fixture.parquet", columns=["season", "fixture"])
    have = set(pf.loc[pf["season"] == LIVE_SEASON, "fixture"])
    miss = sorted(need - have)
    if miss:
        raise Refuse(f"finished fixtures still missing from the player table: {miss}")
    tf = pd.read_parquet(F.PROC / "team_fixtures.parquet", columns=["season", "fixture", "FTHG", "HST"])
    tf = tf[tf["season"] == LIVE_SEASON]
    no_score = sorted(need - set(tf.loc[tf["FTHG"].notna(), "fixture"].astype(int)))
    if no_score:
        raise Refuse(f"finished fixtures missing from the team table: {no_score}")
    no_shots = sorted(need - set(tf.loc[tf["HST"].notna(), "fixture"].astype(int)))
    gws = sorted({f["event"] for f in fixtures if f["id"] in no_shots})
    if no_shots:
        log(f"WARNING: football-data.co.uk lacks {len(no_shots)} finished fixtures {no_shots}: scores come "
            f"from FPL, shots on target are behind for GW {gws}")
    through, extra = data_through(fixtures, need)
    log(f"completeness: {len(need)} finished fixtures present; results up to GW {through}, {extra} later")
    return {"fd_missing_fixtures": no_shots, "shots_missing_gws": gws,
            "data_through_gw": through, "data_extra_matches": extra}


# ----------------------------------------------------------------------------
# Live targets + features
# ----------------------------------------------------------------------------

def live_targets(bootstrap: dict, fixtures: list, nxt: dict, pf: pd.DataFrame, horizons=F.HORIZONS) -> pd.DataFrame:
    deadline = ts(nxt["deadline_time"])
    gws = {nxt["id"] + h - 1: h for h in horizons}
    fd = {t["id"]: audit_football_data.NAME_FIX.get(t["name"], t["name"]) for t in bootstrap["teams"]}
    dl = F.deadlines(pf)
    season_start = dl[(dl["season"] == LIVE_SEASON) & (dl["gw_idx"] == 0)]["deadline"].iloc[0]
    fx = [f for f in fixtures if f.get("event") in gws and not f.get("started")]
    rows = []
    for e in bootstrap["elements"]:
        if e["element_type"] not in (3, 4):
            continue
        for f in fx:
            if e["team"] not in (f["team_h"], f["team_a"]):
                continue
            home = e["team"] == f["team_h"]
            rows.append({
                "code": int(e["code"]), "element": int(e["id"]), "name": e["web_name"], "season": LIVE_SEASON,
                "fixture": int(f["id"]), "round": int(f["event"]), "kickoff_time": ts(f["kickoff_time"]),
                "was_home": home, "position": POS[e["element_type"]],
                "team": fd[e["team"]], "opp": fd[f["team_a"] if home else f["team_h"]],
                "minutes": np.nan, "goals_scored": np.nan, "starts": np.nan,
                "horizon": gws[f["event"]], "issue_round": nxt["id"], "deadline": deadline,
                "season_start": season_start,
            })
    t = pd.DataFrame(rows)
    t["kickoff_time"] = pd.to_datetime(t["kickoff_time"], utc=True)
    t["deadline"] = pd.to_datetime(t["deadline"], utc=True).astype(pf["kickoff_time"].dtype)
    t["kickoff_time"] = t["kickoff_time"].astype(pf["kickoff_time"].dtype)
    t["season_start"] = t["season_start"].astype(pf["kickoff_time"].dtype)
    return t


SOURCE_COLS = ["rows_kickoff", "apps_kickoff", "xg_kickoff", "team_state_kickoff", "opp_state_kickoff"]


def build_live(bootstrap, fixtures, nxt, now) -> tuple[pd.DataFrame, tuple]:
    pf, tf = F.load_inputs()
    targets = live_targets(bootstrap, fixtures, nxt, pf)
    pr = F.priors(pf, tf)
    live = F.assemble(targets.drop(columns=["element"]), F.player_states(pf), F.team_state(tf, pr), pr,
                      F.promoted_by_season(tf))
    live = live.merge(targets[["code", "fixture", "horizon", "element"]], on=["code", "fixture", "horizon"])
    # Leakage guard (the builder is tested in tests/test_leakage.py; re-assert on live rows):
    deadline = live["deadline"].iloc[0]
    for c in SOURCE_COLS:
        s = live[c].dropna()
        if (s >= deadline).any() or (s >= pd.Timestamp(now)).any():
            raise Refuse(f"leakage guard: {c} has a source row at/after the deadline")
    if (live["kickoff_time"] <= pd.Timestamp(now)).any():
        raise Refuse("a target fixture has already kicked off")
    return live, (pf, tf)


# ----------------------------------------------------------------------------
# Archive
# ----------------------------------------------------------------------------

def read_archive() -> pd.DataFrame:
    if not ARCHIVE.exists():
        return pd.DataFrame(columns=ARCHIVE_COLS)
    return pd.read_csv(ARCHIVE)


def unchanged(new: pd.DataFrame, arch: pd.DataFrame, tol: float = 5e-6) -> bool:
    """True if the latest issue for this deadline + model has the same rows and the same p."""
    if arch.empty:
        return False
    same = arch[(arch["deadline"] == new["deadline"].iloc[0]) & (arch["model_version"] == new["model_version"].iloc[0])]
    if same.empty:
        return False
    last = same[same["issued_at"] == same["issued_at"].max()]
    k = ["gw", "horizon", "code", "element", "fixture"]
    a = last.sort_values(k).reset_index(drop=True)
    b = new.sort_values(k).reset_index(drop=True)
    if a.shape[0] != b.shape[0] or not (a[k].to_numpy() == b[k].to_numpy()).all():
        return False
    return bool(np.allclose(a[["p", "p_base", "b"]].to_numpy(float), b[["p", "p_base", "b"]].to_numpy(float), atol=tol))


def append_archive(new: pd.DataFrame) -> None:
    FORECASTS.mkdir(exist_ok=True)
    header = not ARCHIVE.exists()
    if not header:
        with ARCHIVE.open("rb") as f:
            f.seek(0, 2)
            if f.tell() > 0:
                f.seek(-1, 2)
                if f.read(1) != b"\n":
                    raise Refuse("archive.csv does not end with a newline; refusing to append")
    with ARCHIVE.open("a", newline="") as f:
        new[ARCHIVE_COLS].to_csv(f, header=header, index=False, lineterminator="\n")


def fmt_ts(t) -> str:
    return pd.Timestamp(t).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def run(dry_run: bool = False, skip_refresh: bool = False, verify: bool = False) -> int:
    now = utcnow()
    LOGS.mkdir(exist_ok=True)
    logf = (LOGS / "live_forecast.log").open("a")

    def log(msg):
        line = f"[{utcnow():%Y-%m-%dT%H:%M:%SZ}] {msg}"
        print(line)
        logf.write(line + "\n")
        logf.flush()

    rec = {"run_at": fmt_ts(now), "season": LIVE_SEASON, "dry_run": dry_run}
    try:
        if not skip_refresh:
            log("refresh: " + json.dumps(fetch_raw.fetch([LIVE_SEASON], verbose=False)))
        sess = fpl_session()
        bootstrap, fixtures, prov = fetch_live_state(sess, now)
        rec["inputs"] = prov
        nxt = next_event(bootstrap, now)
        rec["next_gw"], rec["deadline"] = nxt["id"], nxt["deadline_time"]
        log(f"next GW {nxt['id']} deadline {nxt['deadline_time']}")
        rec.update(gapfill(sess, bootstrap, fixtures, log))
        run_audits(log)
        rec.update(check_complete(fixtures, rec["waiting_fixtures"], log))

        live, (pf, tf) = build_live(bootstrap, fixtures, nxt, now)
        card = LiveCard.load(LIVE_MODEL_VERSION)
        if verify:  # refit the base model on finished seasons; must match the saved one
            card.verify_base(F.build(pf, tf, seasons=F.TARGET_SEASONS[:-1]))
            log("model: base refit matches the saved model")
        out, rl_info = card.issue(live, F.build(pf, tf, seasons=F.TARGET_SEASONS), pf)
        rec.update(rl_info)
        log(f"rl: replayed {rl_info['rl_decisions_total']} decisions ({rl_info['rl_decisions_now']} at this deadline); "
            f"mean b {rl_info['b_mean']:+.4f}, nonzero share {rl_info['b_nonzero_share']:.3f}")
        new = pd.DataFrame({
            "issued_at": fmt_ts(now), "deadline": fmt_ts(out["deadline"].iloc[0]), "gw": out["round"].astype(int),
            "horizon": out["horizon"].astype(int), "code": out["code"].astype(int),
            "element": out["element"].astype(int), "fixture": out["fixture"].astype(int),
            "p": out["p"].round(6), "p_base": out["p_base"].round(6), "b": out["b"].round(6),
            "model_version": card.version,
        }).sort_values(["horizon", "gw", "fixture", "code"]).reset_index(drop=True)
        rec.update({"model_version": card.version, "rows": len(new),
                    "players": int(new["code"].nunique()), "gws": sorted(new["gw"].unique().tolist())})
        arch = read_archive()
        if unchanged(new, arch):
            rec["appended"] = False
            rec["reason"] = "identical to the latest forecast already issued for this deadline"
            log("archive: inputs unchanged since the last issue for this deadline; nothing appended")
        elif dry_run:
            rec["appended"] = False
            rec["reason"] = "dry run"
            log(f"dry run: would append {len(new)} rows ({rec['players']} players, GWs {rec['gws']})")
            print(new.describe().to_string())
        else:
            context = publication.issue_record(
                rec, new.to_dict("records"), bootstrap, fixtures, observed_at=rec["run_at"])
            completed = utcnow()
            if ts(completed) >= ts(rec["deadline"]) or (live["kickoff_time"] <= ts(completed)).any():
                raise Refuse("forecast completed after the deadline or kickoff")
            rec["completed_at"] = context["completedAt"] = fmt_ts(completed)
            append_archive(new)
            publication.write_issue(context)
            rec["appended"] = True
            log(f"archive: appended {len(new)} rows ({rec['players']} players, GWs {rec['gws']}) "
                f"issued {fmt_ts(now)} before deadline {nxt['deadline_time']}")
        rc = 0
    except Refuse as e:
        rec["refused"] = str(e)
        log(f"REFUSED: {e}")
        rc = 2
    except Exception as e:  # noqa: BLE001
        rec["error"] = f"{type(e).__name__}: {e}"
        log(f"ERROR: {rec['error']}")
        rc = 1
    # Only runs that changed the archive or failed go to the committed provenance log;
    # no-op runs are in logs/live_forecast.log only (keeps GitHub and local copies from diverging).
    if not dry_run and (rec.get("appended") or "refused" in rec or "error" in rec):
        FORECASTS.mkdir(exist_ok=True)
        with RUNS.open("a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    logf.close()
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="do everything except append to the archive")
    ap.add_argument("--skip-refresh", action="store_true", help="don't re-download the vaastav/football-data files")
    ap.add_argument("--verify-model", action="store_true", help="refit the base model and check it matches its card")
    a = ap.parse_args()
    return run(a.dry_run, a.skip_refresh, a.verify_model)


if __name__ == "__main__":
    sys.exit(main())
