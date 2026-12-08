# Accuracy, 2026-27 gameweeks 1-13

Checked after the matches, by running the model as it would have run before each gameweek, trained only on earlier seasons. These are not the rows of [`forecasts/archive.csv`](../forecasts/archive.csv).

"Forecast" is the average chance the model gave. "Actual" is how often those players scored. Log loss measures how close the individual forecasts were: lower is better.

Treat these as a best case. Here every forecast had complete, up-to-date results and the final fixture list, which a live forecast does not always have.

## One gameweek ahead

| Players | Appearances | Forecast | Actual | Log loss | Log loss, same chance for everyone |
|---|---|---|---|---|---|
| All midfielders and forwards | 2,398 | 11.0% | 11.3% | 0.325 | 0.353 |
| The 20 shown on the site | 213 | 17.8% | 23.0% | 0.514 | 0.583 |

The 20 were picked by popularity, so they are not a fair test. The forecasts for them have been too low.

## How much further ahead costs

A forecast three gameweeks ahead cannot cover the first two gameweeks of the season, so these compare all three on the same appearances.

### All midfielders and forwards

| Gameweeks ahead | Appearances | Forecast | Actual | Log loss | Log loss, same chance for everyone |
|---|---|---|---|---|---|
| 1 | 2,036 | 11.1% | 11.1% | 0.319 | 0.349 |
| 2 | 2,036 | 11.1% | 11.1% | 0.321 | 0.349 |
| 3 | 2,036 | 11.0% | 11.1% | 0.323 | 0.349 |

### The 20 players shown on the site

| Gameweeks ahead | Appearances | Forecast | Actual | Log loss | Log loss, same chance for everyone |
|---|---|---|---|---|---|
| 1 | 184 | 18.0% | 20.7% | 0.477 | 0.536 |
| 2 | 184 | 17.8% | 20.7% | 0.480 | 0.536 |
| 3 | 184 | 17.8% | 20.7% | 0.483 | 0.536 |

## Player by player, one gameweek ahead

| Player | Club | Appearances | Matches with a goal | Forecast |
|---|---|---|---|---|
| Haaland | Man City | 13 | 9 | 5.6 |
| B.Fernandes | Man Utd | 12 | 2 | 3.1 |
| Rashford | Man Utd | 6 | 0 | 0.7 |
| Barcola | Liverpool | 11 | 1 | 0.9 |
| Rogers | Chelsea | 13 | 5 | 2.5 |
| Enzo | Man City | 12 | 3 | 2.2 |
| Grealish | Everton | 9 | 0 | 0.6 |
| Saka | Arsenal | 7 | 3 | 1.5 |
| Rice | Arsenal | 12 | 0 | 1.2 |
| Gyökeres | Arsenal | 10 | 0 | 1.6 |
| Anderson | Man City | 13 | 1 | 1.0 |
| Palmer | Chelsea | 13 | 3 | 3.6 |
| Isak | Liverpool | 12 | 6 | 3.9 |
| Henderson | Chelsea | 8 | 1 | 0.3 |
| Garnacho | Aston Villa | 4 | 0 | 0.3 |
| Welbeck | Chelsea | 11 | 0 | 2.3 |
| Cherki | Man City | 10 | 4 | 1.2 |
| Ødegaard | Arsenal | 13 | 3 | 1.4 |
| Munoz | Liverpool | 12 | 3 | 1.1 |
| N.Jackson | Aston Villa | 12 | 5 | 2.9 |

The numbers are in [`metrics.csv`](metrics.csv) (rows ending `_same_matches` are the like-for-like comparison) and [`players.csv`](players.csv).
