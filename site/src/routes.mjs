import data from './data/site.json';

const { seasonId, season, featuredCount, published, players, weeks, forecast } = data;
export const archiveUrl = `/archive/${seasonId}/`;
export const rowId = (r) => `p-${r.code}-f-${r.fixture}`;
export const playerUrl = (code) => profiles.find(p => p.player.code === code)?.url;
export const weekUrl = (gw) => published.includes(gw) ? `/gameweeks/${seasonId}/${gw}/` : null;
export const weekLink = (gw, row) => {
  const url = weekUrl(gw);
  if (url) return row ? `${url}#${rowId(row)}` : url;
  return forecast.gameweeks.some(w => w.number === gw) ? `/#gw-${gw}` : `${archiveUrl}#gw-${gw}`;
};

function page(kind, url, title, description, label, params = {}) {
  return {kind, url, title: `${title} | Will They Score?`, description, label, params};
}

export const home = page('home', '/', 'Premier League goalscorer forecasts',
  `Chances of scoring at least once if they play for ${featuredCount} featured Premier League midfielders and forwards, up to three gameweeks ahead. See past results too.`, 'Forecasts');
export const method = page('method', '/methodology/', 'How we forecast a goal if a player plays',
  'How playing time, scoring history, opponents and recent form feed into Premier League goalscorer forecasts, and how we check the results.', 'How it works');
export const results = page('results', '/results/', 'Premier League scorer forecast accuracy',
  `Compare saved ${season} predictions with checked results and explore the separate ${data.evaluation.window} backtest for all midfielders and forwards and the original ${data.cohortCount}.`, 'Results');
export const archive = page('archive', archiveUrl, `Premier League forecast archive, ${season}`,
  `Find ${season} scoring forecasts by gameweek, with FPL deadlines, pending matches and checked results for the featured players.`, `${season} archive`, {season: seasonId});

export const gameweeks = weeks.filter(w => published.includes(w.number)).map(week => {
  const {number, phase} = week;
  const suffix = phase === 'checked' ? ' and results' : phase === 'locked' ? ' (locked)' : phase === 'earlier' ? ' (earlier issue)' : '';
  const scope = phase === 'checked' ? 'checked results' : phase === 'locked' ? 'pending results' : 'kickoff times';
  return {...page('week', weekUrl(number), `GW${number} goalscorer forecasts${suffix}, Premier League ${season}`,
    `GW${number} of ${season} for the ${featuredCount} featured players. See the chance of scoring if they play, forecast changes and ${scope} by fixture.`,
    `GW${number}`, {season: seasonId, gw: String(number)}), week};
});
const board = forecast.gameweeks.flatMap(week => week.forecasts);
export const profiles = players.map(player => {
  const {name, slug} = player;
  const match = board.find(row => row.code === player.code && row.opponent && !['departed', 'no_forecast'].includes(row.availability));
  const description = match
    ? `Will ${name} score for ${match.club} against ${match.opponent}? See his GW${match.gw} goal probability if he plays, upcoming Premier League fixtures and past results.`
    : `See ${name}’s Premier League scoring forecasts by match, including his chance of a goal if he plays, earlier estimates and results.`;
  return {...page('player', `/players/${slug}/`, `${name} scoring chances`,
    description, name, {slug}), player};
});
export const pages = [home, method, results, archive, ...gameweeks, ...profiles];
export const paths = kind => pages.filter(p => p.kind === kind).map(p => ({params: p.params, props: {page: p}}));
export { data };
