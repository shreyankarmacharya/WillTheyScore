const toolbar = document.querySelector('[data-toolbar]');
const weekButtons = [...document.querySelectorAll('[data-select-week]')];
const weekPanels = [...document.querySelectorAll('[data-week]')];
const search = document.querySelector('[data-search]');
const status = document.querySelector('[data-search-status]');
let activePanel;

function normalized(text) {
  return text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase().trim();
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
  selectWeek(weekButtons[0]);
  toolbar.hidden = false;
}
