# Will They Score?

**[See the forecasts](https://will-they-score.vercel.app/)**

The chance that a Premier League midfielder or forward scores in their next match, if they play. The board covers up to three gameweeks of 2026-27. An unofficial, non-commercial project for fun and learning.

[Methodology](https://will-they-score.vercel.app/methodology/) · [Results](https://will-they-score.vercel.app/results/) · [Season archive](https://will-they-score.vercel.app/archive/2026-27/) · [GW16](https://will-they-score.vercel.app/gameweeks/2026-27/16/)

## How it works

- A model looks at each player's scoring record, how much they play and the match ahead.
- A reinforcement learning agent can nudge that number for recent form. It learned to leave it almost alone.
- [`forecasts/archive.csv`](forecasts/archive.csv) preserves the original probabilities. Issue time is run start. Earlier rows were imported on 8 December, so the timestamps alone cannot establish public availability. [GW16 source revision](https://github.com/shreyankarmacharya/WillTheyScore/commit/82f19ea2f8931e6357de7fabfa561941aa597c3e).

To cite a forecast, link to its gameweek row and include the player, opponent, UTC issue time and “if he plays” condition. [Report a correction](https://github.com/shreyankarmacharya/WillTheyScore/issues/new) to [@shreyankarmacharya](https://github.com/shreyankarmacharya) with the affected URL.

## How accurate is it?

Across all midfielders and forwards in gameweeks 1-13, checked after the matches, forecasts one gameweek ahead said players would score 11.0% of the time. They did 11.3% of the time.

The board features 21 players, including [João Pedro](https://will-they-score.vercel.app/players/joao-pedro-475168/). The weekly comparison and backtest keep the original 20 players picked by Wikipedia page views. The model underestimated that group in the backtest (37.9 scoring appearances forecast, 49 actual). [Full numbers](evaluation/README.md).

## What's in here

| Folder | Contents |
|---|---|
| `scripts/` | Gets the data, trains the model and makes the forecasts |
| `forecasts/` | Every forecast, and the saved model behind them |
| `evaluation/` | How accurate the forecasts have been |
| `site/` | The website |
| `data/` | The list of players shown on the site |
| `tests/` | Checks, including that past forecasts never change |

## Preview the site

With Python 3.11+ and Node 24, use the saved publication inputs. Once the dependencies are installed, rendering makes no upstream requests.

```bash
npm --prefix site ci
npm --prefix site run build
npm --prefix site run preview
```

[Publication records, release checks and source review](site/PUBLICATION.md)

## Run the model

The separate training and forecast pipeline needs the historical Football-Data files in `data/raw/football_data/E0_YYZZ.csv` (2016–17 through 2025–26). Automated requests to this provider are suspended pending review. Retain permitted cached files. Results can update from FPL while shots lag.

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python scripts/fetch_raw.py --all
.venv/bin/python scripts/audit_fpl_archive.py
.venv/bin/python scripts/audit_football_data.py
.venv/bin/python scripts/features.py
.venv/bin/python -m pytest tests/ -q
.venv/bin/python scripts/live_forecast.py --dry-run
```

## Credits

Fantasy Premier League data © The Premier League (official FPL API, non-commercial use). Past seasons: [vaastav/Fantasy-Premier-League](https://github.com/vaastav/Fantasy-Premier-League). Match results: [football-data.co.uk](https://www.football-data.co.uk). The [MIT license](LICENSE) applies to project code only. Third-party data retains its own terms.
