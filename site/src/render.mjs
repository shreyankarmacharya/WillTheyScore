const REPO = 'https://github.com/shreyankarmacharya/WillTheyScore';
const SITE_URL = 'https://shreyankarmacharya.github.io/WillTheyScore/';

const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (character) => entities[character]);
const percent = (value) => `${(value * 100).toFixed(1)}%`;
const integer = (value) => value.toLocaleString('en-GB');
const probabilityTicks = [0, 25, 50, 75, 100];
const tickMarks = probabilityTicks.map(() => '<span></span>').join('');
const tickLabels = probabilityTicks.map((tick) => `<span>${tick}%</span>`).join('');

const dateTime = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  timeZone: 'UTC', hourCycle: 'h23',
});
const date = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
});

function timestamp(value) {
  return `<time datetime="${escapeHtml(value)}">${dateTime.format(new Date(value))} UTC</time>`;
}

const wholePercent = (value) => `${Math.round(value * 100)}%`;
const threeDecimals = (value) => value.toFixed(3);
// FPL's percentage is for its next gameweek only, so it is shown in its own tag and cut from the news.
const newsLine = (news) => news
  .replace(/ - \d+% chance of playing/i, '')
  .replace(/Expected back (\d{1,2} [A-Z][a-z]{2})/, 'FPL expects a return on $1')
  .replace(/ - /g, ', ');
const noFigure = ['departed', 'no_match', 'no_forecast'];
const gameweekList = (numbers) => numbers.length > 1 ? `gameweeks ${numbers.slice(0, -1).join(', ')} and ${numbers.at(-1)}` : `gameweek ${numbers[0]}`;

function availabilityNotes(row) {
  const out = row.availability === 'out' || row.availability === 'departed';
  let flag = '';
  if (row.availability === 'departed') flag = /has (joined|departed|returned)/i.test(row.news) ? 'Left the club' : 'FPL: unavailable';
  else if (row.chanceOfPlaying != null && row.chanceOfPlaying < 100) flag = `FPL: ${row.chanceOfPlaying}% to play`;
  else if (out) flag = 'FPL: unavailable';
  const tag = flag ? `<span class="player-flag"><span class="status-tag${out ? ' status-out' : ''}">${flag}</span></span>` : '';
  const source = row.availability === 'unconfirmed' ? 'Latest news: ' : '';
  const news = row.news
    ? `<span class="player-news${out ? ' news-out' : ''}">${source}${escapeHtml(newsLine(row.news))}</span>`
    : '';
  return `${tag}${news}`;
}

function forecastRow(row) {
  const search = escapeHtml(`${row.name} ${row.club}`);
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
  return `<tr data-player="${search}"${muted ? ' data-out' : ''}>
    <th scope="row">
      <span class="player-name">${escapeHtml(row.name)}</span>
      <span class="player-meta">${escapeHtml(row.club)} <span aria-hidden="true">·</span> ${escapeHtml(row.position)}</span>
      ${availabilityNotes(row)}
    </th>
    <td>${opponent}</td>
    <td class="chance-column">
      <div class="probability">
        <span class="chance-meter" aria-hidden="true"${muted ? '' : ` style="--probability:${value}"`}>
          <span class="chance-ticks">${tickMarks}</span>
          ${muted ? '' : '<span class="chance-fill"></span>\n          <span class="chance-mark"></span>'}
        </span>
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

function coverageLines(coverage) {
  if (!coverage) return '';
  const extra = coverage.extraMatches
    ? ` and ${coverage.extraMatches} later ${coverage.extraMatches === 1 ? 'match' : 'matches'}`
    : '';
  const notes = [];
  if (coverage.missingGws.length && !coverage.extraMatches) notes.push(`Results from ${gameweekList(coverage.missingGws)} were not in yet.`);
  if (coverage.shotsMissingGws.length > 1) notes.push(`Shot figures for ${gameweekList(coverage.shotsMissingGws)} are missing.`);
  return `<dt>Uses results up to</dt>
        <dd>Gameweek ${coverage.throughGw}${extra}</dd>${notes.map((note) => `\n        <dd class="coverage-note">${note}</dd>`).join('')}`;
}

function forecastSection(data) {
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
    <div class="forecast-board">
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
      <p class="board-note">Each row is one player and one match. “If they play” means at least a minute on the pitch. Team news from FPL as of ${timestamp(forecast.teamNewsAt)}.</p>
    </div>
  </section>`;
}

function playerResultRow(row) {
  return `<tr>
    <th scope="row">${escapeHtml(row.name)}</th>
    <td>${integer(row.appearances)}</td>
    <td>${row.expected.toFixed(1)}</td>
    <td>${integer(row.scored)}</td>
  </tr>`;
}

function liveRecord(data) {
  const weeks = data.liveRecord;
  if (!weeks.length) return '';
  const total = (group, field) => weeks.reduce((sum, week) => sum + week[group][field], 0);
  const cells = (value) => ['all', 'featured'].map((group) =>
    `<td>${integer(value(group, 'appearances'))}</td><td>${value(group, 'expected').toFixed(1)}</td><td>${integer(value(group, 'scored'))}</td>`).join('');
  const early = weeks.length < 6 ? ' It is still early, so expect gaps between the two.' : '';
  const columns = '<th scope="col">Played</th><th scope="col">Forecast</th><th scope="col">Actual</th>';
  return `<section class="live-record" aria-labelledby="live-title">
      <h3 id="live-title" class="results-subtitle">Live forecasts</h3>
      <p>“Forecast” is the expected number of scorers among those who played, and “Actual” is how many scored.${early}</p>
      <div class="evaluation-scroll" tabindex="0" role="region" aria-label="Live forecasts by gameweek">
        <table class="data-table record-table">
          <thead>
            <tr><th scope="col" rowspan="2">Week</th><th scope="colgroup" colspan="3">All midfielders and forwards</th><th scope="colgroup" colspan="3">The ${data.featuredCount} on this page</th></tr>
            <tr>${columns}${columns}</tr>
          </thead>
          <tbody>${weeks.map((week) => `<tr><th scope="row">GW${week.number}</th>${cells((group, field) => week[group][field])}</tr>`).join('\n')}</tbody>
          <tfoot><tr><th scope="row">Total</th>${cells(total)}</tr></tfoot>
        </table>
      </div>
      <p class="section-source">Updates after each gameweek. <a href="${REPO}/blob/main/forecasts/archive.csv">See every saved forecast on GitHub</a></p>
    </section>`;
}

function evaluationSection(data) {
  const evaluation = data.evaluation;
  const nextWeek = evaluation.horizons.find((row) => row.horizon === 1);
  const comparison = nextWeek.logLoss < nextWeek.flatLogLoss
    ? `, and more accurate than giving every player the same ${wholePercent(nextWeek.flatRate)} chance (log loss ${threeDecimals(nextWeek.logLoss)} vs. ${threeDecimals(nextWeek.flatLogLoss)}, where lower is better)`
    : '';
  const featuredForecast = evaluation.featuredExpected / evaluation.featuredAppearances;
  const featuredActual = evaluation.featuredScored / evaluation.featuredAppearances;
  const direction = featuredForecast < featuredActual ? 'underpredicted' : 'overpredicted';
  return `<section id="results" class="content-section" aria-labelledby="results-title">
    <header class="section-heading">
      <h2 id="results-title">How accurate has it been?</h2>
      <p>These are forecasts made one gameweek ahead. Live forecasts were saved before the deadline.</p>
    </header>
    ${liveRecord(data)}
    <section aria-labelledby="backtest-title">
      <h3 id="backtest-title" class="results-subtitle backtest-title">Backtest · ${escapeHtml(evaluation.window)}</h3>
      <div class="backtest-intro">
        <p>I started publishing forecasts partway through this season. As I wanted to test the model on more matches, I went back to gameweeks ${escapeHtml(evaluation.window.replace('GW', ''))} and had it forecast them as if they had not been played yet. It could not see the results of those already played matches. I then compared its forecasts with what really happened. That is what a backtest is.</p>
      </div>
    </section>
    <section class="groups" aria-labelledby="groups-title">
      <h3 id="groups-title" class="results-subtitle backtest-title">All players vs. the ${data.featuredCount} on this page</h3>
      <div class="backtest-intro">
        <p>The model was tested on every Premier League midfielder and forward, not just the ${data.featuredCount} shown on this page. Across all of them, its forecasts were close to what happened${comparison}.</p>
        <p>The ${data.featuredCount} featured players were chosen by Wikipedia page views. That is a limitation: they are not a representative sample, and the model ${direction} how often they scored. One likely reason, which I haven’t tested, is that players who are scoring get looked up more.</p>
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
          <h4 id="featured-title">The ${data.featuredCount} featured players</h4>
          <p class="muted">${integer(evaluation.featuredAppearances)} appearances in the backtest</p>
          <dl class="score-pair">
            <div><dt>Average chance forecast</dt><dd>${percent(featuredForecast)}</dd></div>
            <div><dt>How often they scored</dt><dd>${percent(featuredActual)}</dd></div>
          </dl>
        </section>
      </div>
      <details class="player-results">
        <summary>The ${data.featuredCount} featured players one by one</summary>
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

function methodSection(data) {
  const [start, end] = data.pageviewWindow.map((value) => date.format(new Date(value)));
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
        <p>Every forecast is saved publicly with the time it was made, and old ones are never changed. The one that counts is the last one before the gameweek deadline.</p>
        <p>The ${data.featuredCount} players were picked by how often their Wikipedia pages were viewed from ${start} to ${end}. Fixtures and team news come from FPL, fetched ${timestamp(data.forecast.snapshotAt)}.</p>
        <p><a href="${REPO}/blob/main/forecasts/archive.csv">See every forecast</a></p>
      </section>
    </div>
  </section>`;
}

export function renderSite(data, { styles, controls }) {
  const description = `The chance that each of ${data.featuredCount} popular Premier League players scores in their next matches.`;
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="description" content="${description}" />
  <title>Premier League scoring forecasts | Will They Score?</title>
  <link rel="icon" type="image/png" sizes="180x180" href="icon.png" />
  <link rel="apple-touch-icon" href="icon.png" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="Will They Score?" />
  <meta property="og:title" content="Will They Score? Premier League scoring forecasts" />
  <meta property="og:description" content="${description}" />
  <meta property="og:url" content="${SITE_URL}" />
  <meta property="og:image" content="${SITE_URL}preview.png" />
  <meta property="og:image:width" content="1200" />
  <meta property="og:image:height" content="630" />
  <meta property="og:image:alt" content="Will They Score? Premier League scoring forecasts" />
  <meta name="twitter:card" content="summary_large_image" />
  <style>${styles}</style>
</head>
<body>
  <a class="skip-link" href="#forecasts">Skip to the forecasts</a>
  <header class="site-header">
    <div class="shell header-inner">
      <a class="wordmark" href="#forecasts">Will They Score?</a>
      <nav class="site-nav" aria-label="Main navigation">
        <a href="#forecasts">Forecasts</a>
        <a href="#results">Results</a>
        <a href="#method">How it works</a>
      </nav>
    </div>
  </header>
  <main class="shell">
    ${forecastSection(data)}
    ${evaluationSection(data)}
    ${methodSection(data)}
  </main>
  <footer class="site-footer">
    <div class="shell footer-inner">
      <span>Will They Score?</span>
      <p>Fantasy Premier League data © The Premier League. Historical data from the vaastav Fantasy Premier League archive and football-data.co.uk.</p>
      <a href="${REPO}">Project repository</a>
    </div>
  </footer>
  <script>${controls}</script>
</body>
</html>`;
}
