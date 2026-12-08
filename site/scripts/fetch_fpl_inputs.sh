#!/usr/bin/env bash
# Saves the current FPL bootstrap-static and fixtures, plus the results of finished gameweeks,
# under data/raw/live_inputs/ so that site/scripts/export_data.py can label fixtures, read team
# news and score the saved forecasts on a fresh checkout.
set -euo pipefail
cd "$(dirname "$0")/../.."

UA="WillTheyScore/0.2 (non-commercial research; python-requests)"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
dir="data/raw/live_inputs/$(date -u +%Y/%m/%d)"
mkdir -p "$dir"

for endpoint in bootstrap-static fixtures; do
  curl -fsS --retry 3 --retry-delay 5 -A "$UA" \
    "https://fantasy.premierleague.com/api/$endpoint/" | gzip > "$dir/${stamp}_${endpoint}.json.gz"
  sleep 2
done
# Results from gameweek 13 on, once FPL has finished checking them.
mkdir -p data/raw/live_inputs/results
finished=$(gunzip -c "$dir/${stamp}_bootstrap-static.json.gz" | python3 -c \
  'import json, sys; print(*[e["id"] for e in json.load(sys.stdin)["events"] if e["id"] >= 13 and e["data_checked"]])')
for gw in $finished; do
  curl -fsS --retry 3 --retry-delay 5 -A "$UA" \
    "https://fantasy.premierleague.com/api/event/$gw/live/" | gzip > "data/raw/live_inputs/results/gw$gw.json.gz"
  sleep 2
done
echo "Saved FPL inputs at $stamp"
