import { playerUrl } from './routes.mjs';
export const REPO = 'https://github.com/shreyankarmacharya/WillTheyScore';

const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (character) => entities[character]);
export const percent = (value) => `${(value * 100).toFixed(1)}%`;
export const integer = (value) => value.toLocaleString('en-GB');
const probabilityTicks = [0, 25, 50, 75, 100];
export const tickMarks = probabilityTicks.map(() => '<span></span>').join('');
export const tickLabels = tickMarks;

const dateTime = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  timeZone: 'UTC', hourCycle: 'h23',
});
export const date = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
});

export function timestamp(value, observed = false) {
  return `<time${observed ? ' data-observed' : ''} datetime="${escapeHtml(value)}">${dateTime.format(new Date(value))} UTC</time>`;
}

export const threeDecimals = (value) => value.toFixed(3);
// FPL's percentage is for its next gameweek only, so it is shown in its own tag and cut from the news.
const newsLine = (news) => news
  .replace(/ - \d+% chance of playing/i, '')
  .replace(/Expected back (\d{1,2} [A-Z][a-z]{2})/, 'FPL expects a return on $1')
  .replace(/ - /g, ', ');
export const noFigure = ['departed', 'no_match', 'no_forecast'];
export const gameweekList = (numbers) => numbers.length > 1 ? `gameweeks ${numbers.slice(0, -1).join(', ')} and ${numbers.at(-1)}` : `gameweek ${numbers[0]}`;

export function availabilityNotes(row) {
  const out = row.availability === 'out' || row.availability === 'departed';
  let flag = '';
  if (row.availability === 'departed') flag = /has (joined|departed|returned)/i.test(row.news) ? 'Left the club' : 'FPL: unavailable';
  else if (row.chanceOfPlaying != null && row.chanceOfPlaying < 100) flag = `FPL: ${row.chanceOfPlaying}% to play`;
  else if (out) flag = 'FPL: unavailable';
  else if (row.availability === 'doubtful') flag = 'FPL: doubtful';
  else if (row.availability === 'unconfirmed' && !row.news) flag = 'Availability uncertain';
  const tag = flag ? `<span class="player-flag"><span class="status-tag${out ? ' status-out' : ''}">${flag}</span></span>` : '';
  const source = row.availability === 'unconfirmed' ? 'Latest news: ' : '';
  const news = row.news
    ? `<span class="player-news${out ? ' news-out' : ''}">${source}${escapeHtml(newsLine(row.news))}</span>`
    : '';
  return `${tag}${news}`;
}


export function playerName(row) {
  const url = playerUrl(row.code);
  const name = escapeHtml(row.name);
  return url ? `<a class="profile-link" href="${url}">${name}</a>` : name;
}

export function meter(row, muted = false) {
  const value = percent(row.probability);
  return `<span class="chance-meter" aria-hidden="true"${muted ? '' : ` style="--probability:${value}"`}>
    <span class="chance-ticks">${tickMarks}</span>
    ${muted ? '' : '<span class="chance-fill"></span><span class="chance-mark"></span>'}
  </span>`;
}

export const lead = h => h === 1 ? '1 gameweek ahead' : `${h} gameweeks ahead`;
export const status = {checked: 'Results checked', locked: 'Locked · Results pending', upcoming: 'Upcoming', earlier: 'Awaiting next forecast'};
export const outcome = {
  absent: 'Did not play', scored: 'Scored', played: 'Played, no goal', pending: 'Results pending',
  unresolved: 'Unresolved', moved: 'Rescheduled',
};
