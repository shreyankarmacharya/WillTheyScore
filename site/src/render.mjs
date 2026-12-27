import { REPO, escapeHtml, percent, integer, date, timestamp, threeDecimals,
  availabilityNotes, noFigure, gameweekList, playerName, meter, tickLabels } from './format.mjs';
import { weekUrl, weekLink, archiveUrl } from './routes.mjs';

const clubs = { 'Man City': 'Manchester City', 'Man Utd': 'Manchester United Man United', Spurs: 'Tottenham Hotspur' };

function forecastRow(row) {
  const search = escapeHtml(`${row.name} ${row.aliases} ${row.club} ${clubs[row.club] || ''}`);
  const empty = noFigure.includes(row.availability);
  const muted = empty || row.availability === 'out';
  const value = empty ? '' : percent(row.probability);
  const condition = row.availability === 'available' || row.dueBack ? '' : '<span class="if-play"><span class="visually-hidden"> </span>if they play</span>';
  const figure = empty
    ? '<span class="probability-value"><span aria-hidden="true">–</span><span class="visually-hidden">No forecast</span></span>'
    : `<span class="probability-value">${value}${condition}</span>`;
  const reason = row.availability === 'no_match' ? 'No match this gameweek' : 'No forecast';
  const opponent = row.opponent
    ? `<span class="opponent">${escapeHtml(row.opponent)}</span><span class="venue">${escapeHtml(row.venue)}</span>`
    : `<span class="venue">${reason}</span>`;
  const identity = empty ? '' : ` data-forecast="${row.gw}-${row.code}-${row.fixture}"`;
  return `<tr data-player="${search}"${identity}${muted ? ' data-out' : ''}>
    <th scope="row">
      <span class="player-name">${playerName(row)}</span>
      <span class="player-meta">${escapeHtml(row.club)} <span aria-hidden="true">·</span> ${escapeHtml(row.position)}</span>
      ${availabilityNotes(row)}
    </th>
    <td>${opponent}</td>
    <td class="chance-column">
      <div class="probability">
        ${meter(row, muted)}
        ${figure}
      </div>
    </td>
  </tr>`;
}

function forecastPanel(week) {
  const lead = week.horizon === 1 ? '1 gameweek ahead' : `${week.horizon} gameweeks ahead`;
  const note = week.isNext
    ? 'Percentages are the chance of scoring if they play. FPL’s own chance of playing is shown separately, under players it has flagged.'
    : 'Percentages are the chance of scoring if they play. Injury and suspension news is the latest from FPL and does not confirm who can play in this match.';
  const order = week.isNext ? ', with players FPL rules out listed last' : '';
  return `<section class="forecast-panel" id="gw-${week.number}" data-week="${week.number}" aria-labelledby="gw-title-${week.number}">
    <div class="panel-heading">
      <div class="week-context">
        <h2 id="gw-title-${week.number}">Gameweek ${week.number}</h2>
        <p>FPL deadline ${timestamp(week.deadline)}</p>
        ${weekUrl(week.number) ? `<a class="full-week" href="${weekUrl(week.number)}">Full gameweek <span aria-hidden="true">→</span></a>` : ''}
      </div>
      <p class="horizon">${lead}${week.horizon > 1 ? '<span> · Lower confidence</span>' : ''}</p>
    </div>
    <p class="panel-note">${note}</p>
    <table class="forecast-table">
      <caption class="visually-hidden">Chance of scoring if they play in Gameweek ${week.number}, highest first${order}</caption>
      <thead><tr>
        <th scope="col">Player</th>
        <th scope="col">Opponent</th>
        <th class="chance-column" scope="col">
          <div class="probability">
            <span class="chance-scale" aria-hidden="true">${tickLabels}</span>
            <span>Chance if they play</span>
          </div>
        </th>
      </tr></thead>
      <tbody>
        ${week.forecasts.map(forecastRow).join('\n')}
        <tr data-empty hidden><td colspan="3">No players match your search.</td></tr>
      </tbody>
    </table>
  </section>`;
}

export function coverageLines(coverage) {
  if (!coverage) return '';
  const extra = coverage.extraMatches
    ? ` and ${coverage.extraMatches} later ${coverage.extraMatches === 1 ? 'match' : 'matches'}`
    : '';
  const notes = [];
  if (coverage.missingGws.length && !coverage.extraMatches) notes.push(`Results from ${gameweekList(coverage.missingGws)} were not in yet.`);
  if (coverage.shotsMissingGws.length) notes.push(`Shot figures for ${gameweekList(coverage.shotsMissingGws)} are missing.`);
  return `<dt>Uses results up to</dt>
        <dd>Gameweek ${coverage.throughGw}${extra}</dd>${notes.map((note) => `\n        <dd class="coverage-note">${note}</dd>`).join('')}`;
}

export function forecastSection(data) {
  const { forecast, featuredCount } = data;
  const weeks = forecast.gameweeks;
  return `<section id="forecasts" class="forecast-section" aria-labelledby="forecast-title">
    <header class="intro">
      <div>
        <p class="season">${escapeHtml(data.season)} season · ${featuredCount} featured players</p>
        <h1 id="forecast-title">Premier League scoring forecasts</h1>
        <p class="intro-copy">Chance of scoring at least once, if they play</p>
      </div>
      <dl class="issue">
        <dt>Forecast issued</dt>
        <dd>${timestamp(forecast.issuedAt)}</dd>
        ${coverageLines(forecast.dataCoverage)}
      </dl>
    </header>
    ${!weeks.length ? `<div class="forecast-board waiting">
      <h2>${forecast.next ? 'Awaiting next forecast' : 'Season complete'}</h2>
      <p>The last forecast closed at ${timestamp(forecast.cutoff)}. <a href="${archiveUrl}">See the archive and results</a>.</p>
    </div>` : `<div class="forecast-board" data-cutoff="${escapeHtml(forecast.cutoff)}">
      <p class="expiry" data-expiry hidden>This issue has closed. <a href="${archiveUrl}">Check the archive for results</a>.</p>
      <div class="board-toolbar" data-toolbar hidden>
        <div class="gameweeks" role="group" aria-label="Select a gameweek">
          ${weeks.map((week, index) => `<button type="button" data-select-week="${week.number}" aria-controls="gw-${week.number}" aria-pressed="${index === 0}">GW${week.number}</button>`).join('\n')}
        </div>
        <label class="search">
            <span class="visually-hidden">Search player or club</span>
            <input type="search" data-search placeholder="Search player or club" autocomplete="off" />
        </label>
      </div>
      <p class="visually-hidden" data-search-status aria-live="polite"></p>
      ${weeks.map(forecastPanel).join('\n')}
      <p class="board-note">Each row is one player and one match. “If they play” means at least a minute on the pitch. Team news from FPL as of ${timestamp(forecast.teamNewsAt, true)}.</p>
    </div>`}
  </section>`;
}

function playerResultRow(row) {
  return `<tr>
    <th scope="row">${playerName(row)}</th>
    <td>${integer(row.appearances)}</td>
    <td>${row.expected.toFixed(1)}</td>
    <td>${integer(row.scored)}</td>
  </tr>`;
}

export function liveRecord(data, detailed = false) {
  const weeks = data.liveRecord;
  if (!weeks.length) return '';
  const total = (group, field) => weeks.reduce((sum, week) => sum + week[group][field], 0);
  const cells = (value) => ['all', 'featured'].map((group) =>
    `<td>${integer(value(group, 'appearances'))}</td><td>${value(group, 'expected').toFixed(2)}</td><td>${integer(value(group, 'scored'))}</td>`).join('');
  const early = weeks.length < 6 ? ' It is still early, so expect gaps between the two.' : '';
  const columns = '<th scope="col">Played</th><th scope="col">Forecast</th><th scope="col">Actual</th>';
  return `<section class="live-record" aria-labelledby="live-title">
      <h3 id="live-title" class="results-subtitle">Saved forecasts</h3>
      <p>“Forecast” is the expected number of scorers among those who played, and “Actual” is how many scored.${early}</p>
      <div class="evaluation-scroll" tabindex="0" role="region" aria-label="Live forecasts by gameweek">
        <table class="data-table record-table">
          <caption class="visually-hidden">One-week scoring forecasts and actual scoring appearances</caption>
          <thead>
            <tr><th scope="col" rowspan="2">Week</th><th scope="colgroup" colspan="3">All midfielders and forwards</th><th scope="colgroup" colspan="3">Original ${data.cohortCount}</th></tr>
            <tr>${columns}${columns}</tr>
          </thead>
          <tbody>${weeks.map((week) => `<tr id="record-${week.number}"><th scope="row"><a href="${weekLink(week.number)}">GW${week.number}</a></th>${cells((group, field) => week[group][field])}</tr>`).join('\n')}</tbody>
          <tfoot><tr><th scope="row">Total</th>${cells(total)}</tr></tfoot>
        </table>
      </div>
      <p class="section-source">${detailed ? '' : '<a href="/results/">Full results and accuracy measures</a> · '}<a href="${REPO}/blob/main/forecasts/archive.csv">See every saved forecast on GitHub</a></p>
    </section>`;
}

export function evaluationSection(data) {
  const evaluation = data.evaluation;
  const nextWeek = evaluation.horizons.find((row) => row.horizon === 1);
  const comparison = nextWeek.logLoss < nextWeek.flatLogLoss
    ? `, and more accurate than giving every player the same ${percent(nextWeek.flatRate)} chance (log loss ${threeDecimals(nextWeek.logLoss)} vs. ${threeDecimals(nextWeek.flatLogLoss)}, where lower is better)`
    : '';
  const featuredForecast = evaluation.featuredExpected / evaluation.featuredAppearances;
  const featuredActual = evaluation.featuredScored / evaluation.featuredAppearances;
  const direction = featuredForecast < featuredActual ? 'underpredicted' : 'overpredicted';
  return `<section id="results" class="content-section" aria-labelledby="results-title">
    <header class="section-heading">
      <h2 id="results-title">How accurate has it been?</h2>
      <p>These are forecasts made one gameweek ahead. Saved forecasts and the retrospective test are reported separately.</p>
    </header>
    ${liveRecord(data)}
    <section aria-labelledby="backtest-title">
      <h3 id="backtest-title" class="results-subtitle backtest-title">Backtest · ${escapeHtml(evaluation.window)}</h3>
      <div class="backtest-intro">
        <p>I replayed the first part of the season using results available before each match. This backtest had a complete fixture list and up-to-date results, an advantage over live forecasts.</p>
      </div>
    </section>
    <section class="groups" aria-labelledby="groups-title">
      <h3 id="groups-title" class="results-subtitle backtest-title">All players vs. the original ${data.cohortCount}</h3>
      <div class="backtest-intro">
        <p>We tested the model on every Premier League midfielder and forward. Across all of them, its forecasts were close to what happened${comparison}.</p>
        <p>We chose the original ${data.cohortCount} players by Wikipedia page views. They are an unusual sample. The model ${direction} how often they scored. One likely reason, which I haven’t tested, is that players who are scoring get looked up more.</p>
      </div>
      <div class="result-grid">
        <section class="all-result" aria-labelledby="all-title">
          <h4 id="all-title">All midfielders and forwards</h4>
          <p class="muted">${integer(nextWeek.appearances)} appearances in the backtest</p>
          <dl class="score-pair">
            <div><dt>Average chance forecast</dt><dd>${percent(nextWeek.forecastRate)}</dd></div>
            <div><dt>How often they scored</dt><dd>${percent(nextWeek.observedRate)}</dd></div>
          </dl>
        </section>
        <section class="feature-result" aria-labelledby="featured-title">
          <h4 id="featured-title">The original ${data.cohortCount} players</h4>
          <p class="muted">${integer(evaluation.featuredAppearances)} appearances in the backtest</p>
          <dl class="score-pair">
            <div><dt>Average chance forecast</dt><dd>${percent(featuredForecast)}</dd></div>
            <div><dt>How often they scored</dt><dd>${percent(featuredActual)}</dd></div>
          </dl>
        </section>
      </div>
      <details class="player-results">
        <summary>The original ${data.cohortCount} players one by one</summary>
        <div class="evaluation-scroll" tabindex="0" role="region" aria-label="Player by player results">
          <table class="data-table">
            <thead><tr><th scope="col">Player</th><th scope="col">Appearances</th><th scope="col">Forecast</th><th scope="col">Actual</th></tr></thead>
            <tbody>${evaluation.players.map(playerResultRow).join('\n')}</tbody>
          </table>
        </div>
      </details>
      <p class="section-source"><a href="${REPO}/blob/main/evaluation/README.md">See the full numbers on GitHub</a></p>
    </section>
  </section>`;
}

export function methodSection(data) {
  const [start, end] = data.pageviewWindow.map((value) => date.format(new Date(value)));
  const additions = data.players.filter(p => !p.inCohort).map(playerName);
  return `<section id="method" class="content-section" aria-labelledby="method-title">
    <header class="section-heading">
      <h2 id="method-title">How it works</h2>
      <p>Each forecast comes from a player’s scoring record, how much they play and the match ahead. The model was trained using the data from the 2022–23 to 2025–26 seasons.</p>
    </header>
    <dl class="method-inputs">
      <div>
        <dt>Scoring record</dt>
        <dd>Goals, and the quality of chances they get, over their last 38 appearances. Players with little history are treated as closer to average.</dd>
      </div>
      <div>
        <dt>Playing time</dt>
        <dd>How often they have started lately and how long they tend to play.</dd>
      </div>
      <div>
        <dt>The match</dt>
        <dd>How strong both teams are, whether it is at home, and the player’s position.</dd>
      </div>
    </dl>
    <div class="method-detail">
      <section>
        <h3>A recent-form adjustment</h3>
        <p>I tested a reinforcement-learning adjustment that nudges a forecast up or down after a good or bad run. It generally left the forecasts close to the base model. That is a finding about this adjustment, not about recent form in general.</p>
      </section>
      <section>
        <h3>Made before the matches</h3>
        <p>Each issue records when the forecast run started. We evaluate the last eligible one-week forecast for each match.</p>
        <p>We chose the original ${data.cohortCount} players by Wikipedia page views from ${start} to ${end}.${additions.length ? ` We later added ${additions.join(', ')} to the board.` : ''} Fixtures and availability come from FPL.</p>
        <p><a href="${REPO}/blob/main/forecasts/archive.csv">See every forecast</a> · <a href="/methodology/">Read the methodology</a></p>
      </section>
    </div>
  </section>`;
}
