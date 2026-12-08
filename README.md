# Will They Score?

**[See the forecasts](https://shreyankarmacharya.github.io/WillTheyScore/)**

The chance that a Premier League midfielder or forward scores in their next match, if they play. It covers the next three gameweeks of 2026-27 and updates by itself. A non-commercial project for fun and learning, not for betting.

## How it works

- A model looks at each player's scoring record, how much they play and the match ahead.
- A reinforcement learning agent can nudge that number for recent form. It learned to leave it almost alone.
- Every forecast is added to [`forecasts/archive.csv`](forecasts/archive.csv) before the gameweek deadline and never changed, so the commit history shows when it was made.

## How accurate is it?

Across all midfielders and forwards in gameweeks 1-13, checked after the matches, forecasts one gameweek ahead said players would score 11.0% of the time. They did 11.3% of the time.

The site shows 20 popular players, picked by Wikipedia page views. Forecasts for them have been too low (37.9 matches with a goal forecast, 49 actual), so treat them as fun to follow, not as a fair test. [Full numbers](evaluation/README.md).

## What's in here

| Folder | Contents |
|---|---|
| `scripts/` | Gets the data, trains the model and makes the forecasts |
| `forecasts/` | Every forecast, and the saved model behind them |
| `evaluation/` | How accurate the forecasts have been |
| `site/` | The website |
| `data/` | The list of players shown on the site |
| `tests/` | Checks, including that past forecasts never change |

## Run it yourself

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python scripts/fetch_raw.py --all
.venv/bin/python scripts/audit_fpl_archive.py
.venv/bin/python scripts/audit_football_data.py
.venv/bin/python scripts/features.py
.venv/bin/python -m pytest tests/ -q
.venv/bin/python scripts/live_forecast.py --dry-run
```

To build the website, then open `site/dist/index.html`:

```bash
site/scripts/fetch_fpl_inputs.sh && python3 site/scripts/export_data.py && npm --prefix site ci && npm --prefix site run build
```

## Credits

Fantasy Premier League data © The Premier League (official FPL API, non-commercial use). Past seasons: [vaastav/Fantasy-Premier-League](https://github.com/vaastav/Fantasy-Premier-League). Match results: [football-data.co.uk](https://www.football-data.co.uk). Code under the [MIT license](LICENSE).
