const toolbar = document.querySelector('[data-toolbar]');
const weekButtons = [...document.querySelectorAll('[data-select-week]')];
const weekPanels = [...document.querySelectorAll('[data-week]')];
const search = document.querySelector('[data-search]');
const status = document.querySelector('[data-search-status]');
let activePanel;

function normalized(text) {
  return text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase().replaceAll('ø', 'o').replace(/\s+/g, ' ').trim();
}

function filterPlayers() {
  const query = normalized(search.value);
  let visible = 0;
  for (const row of activePanel.querySelectorAll('[data-player]')) {
    row.hidden = !normalized(row.dataset.player).includes(query);
    if (!row.hidden) visible += 1;
  }
  activePanel.querySelector('[data-empty]').hidden = visible > 0;
  status.textContent = `${visible} ${visible === 1 ? 'player' : 'players'} for Gameweek ${activePanel.dataset.week}.`;
}

function selectWeek(button) {
  for (const candidate of weekButtons) {
    candidate.setAttribute('aria-pressed', String(candidate === button));
  }
  for (const panel of weekPanels) {
    panel.hidden = panel.dataset.week !== button.dataset.selectWeek;
    if (!panel.hidden) activePanel = panel;
  }
  filterPlayers();
}

if (weekButtons.length > 0) {
  for (const button of weekButtons) {
    button.addEventListener('click', () => selectWeek(button));
  }
  search.addEventListener('input', filterPlayers);
  function openFragment() {
    const button = weekButtons.find(b => '#' + b.getAttribute('aria-controls') === location.hash);
    if (button) {
      selectWeek(button);
      activePanel.scrollIntoView();
    }
  }
  selectWeek(weekButtons[0]);
  openFragment();
  window.addEventListener('hashchange', openFragment);
  const board = document.querySelector('[data-cutoff]');
  const expiry = board.querySelector('[data-expiry]');
  function checkDeadline() {
    expiry.hidden = Date.now() < Date.parse(board.dataset.cutoff);
  }
  checkDeadline();
  setInterval(checkDeadline, 60000);
  toolbar.hidden = false;
}
