// Точка входа UI: выпадающие окна, выдвижные панели VS Code, вкладки и опрос координат.
const DROPDOWN_NAMES = ['connect', 'power', 'shutdown', 'settings'];

function closeDropdowns() {
  for (const name of DROPDOWN_NAMES) {
    const btn = document.getElementById('dd-btn-' + name);
    const panel = document.getElementById('dd-panel-' + name);
    const wrap = panel && panel.parentElement;
    if (wrap && wrap.classList) wrap.classList.remove('open');
    if (btn && typeof btn.setAttribute === 'function') btn.setAttribute('aria-expanded', 'false');
  }
}

function openDropdown(name) {
  closeDropdowns();
  const btn = document.getElementById('dd-btn-' + name);
  const panel = document.getElementById('dd-panel-' + name);
  const wrap = panel && panel.parentElement;
  if (wrap && wrap.classList) wrap.classList.add('open');
  if (btn && typeof btn.setAttribute === 'function') btn.setAttribute('aria-expanded', 'true');
}

function toggleDropdown(name) {
  const panel = document.getElementById('dd-panel-' + name);
  const wrap = panel && panel.parentElement;
  const wasOpen = Boolean(wrap && wrap.classList && wrap.classList.contains('open'));
  if (wasOpen) {
    closeDropdowns();
  } else {
    openDropdown(name);
  }
}

function setLeftSidebar(open, view) {
  window.AppState.leftOpen = Boolean(open);
  if (view) window.AppState.leftView = view;
  const sidebar = document.getElementById('left-sidebar');
  if (sidebar && sidebar.classList) {
    sidebar.classList.toggle('collapsed', !window.AppState.leftOpen);
  }
  const boardsView = document.getElementById('left-view-boards');
  const toolsView = document.getElementById('left-view-tools');
  if (boardsView && boardsView.classList) {
    boardsView.classList.toggle('hidden', window.AppState.leftView !== 'boards');
  }
  if (toolsView && toolsView.classList) {
    toolsView.classList.toggle('hidden', window.AppState.leftView !== 'tools');
  }
  const actBoards = document.getElementById('act-boards');
  const actTools = document.getElementById('act-tools');
  if (actBoards && actBoards.classList) {
    actBoards.classList.toggle('active', window.AppState.leftOpen && window.AppState.leftView === 'boards');
  }
  if (actTools && actTools.classList) {
    actTools.classList.toggle('active', window.AppState.leftOpen && window.AppState.leftView === 'tools');
  }
}

function setRightSidebar(open) {
  window.AppState.rightOpen = Boolean(open);
  const sidebar = document.getElementById('right-sidebar');
  if (sidebar && sidebar.classList) {
    sidebar.classList.toggle('collapsed', !window.AppState.rightOpen);
  }
  const toggleBtn = document.getElementById('btn-toggle-right');
  if (toggleBtn && toggleBtn.classList) {
    toggleBtn.classList.toggle('active', window.AppState.rightOpen);
  }
  if (toggleBtn && typeof toggleBtn.setAttribute === 'function') {
    toggleBtn.setAttribute('aria-expanded', window.AppState.rightOpen ? 'true' : 'false');
  }
}

for (const name of DROPDOWN_NAMES) {
  const trigger = document.getElementById('dd-btn-' + name);
  if (trigger) {
    trigger.addEventListener('click', (e) => {
      if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
      toggleDropdown(name);
    });
  }
  const closeBtn = document.getElementById('dd-close-' + name);
  if (closeBtn) {
    closeBtn.addEventListener('click', closeDropdowns);
  }
}

if (typeof document.addEventListener === 'function') {
  document.addEventListener('click', (e) => {
    if (!e.target || typeof e.target.closest !== 'function' || !e.target.closest('.dropdown')) {
      closeDropdowns();
    }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeDropdowns();
  });
}

const actBoards = document.getElementById('act-boards');
if (actBoards) {
  actBoards.addEventListener('click', () => {
    const same = window.AppState.leftOpen && window.AppState.leftView === 'boards';
    setLeftSidebar(!same, 'boards');
  });
}
const actTools = document.getElementById('act-tools');
if (actTools) {
  actTools.addEventListener('click', () => {
    const same = window.AppState.leftOpen && window.AppState.leftView === 'tools';
    setLeftSidebar(!same, 'tools');
  });
}
const collapseLeft = document.getElementById('btn-collapse-left');
if (collapseLeft) collapseLeft.addEventListener('click', () => setLeftSidebar(false));
const collapseLeftTools = document.getElementById('btn-collapse-left-tools');
if (collapseLeftTools) collapseLeftTools.addEventListener('click', () => setLeftSidebar(false));

const toggleRightBtn = document.getElementById('btn-toggle-right');
if (toggleRightBtn) toggleRightBtn.addEventListener('click', () => setRightSidebar(!window.AppState.rightOpen));
const collapseRightBtn = document.getElementById('btn-collapse-right');
if (collapseRightBtn) collapseRightBtn.addEventListener('click', () => setRightSidebar(false));

const newTabBtn = document.getElementById('btn-new-tab');
if (newTabBtn) newTabBtn.addEventListener('click', () => window.createNewTab());
const newTabSideBtn = document.getElementById('btn-new-tab-side');
if (newTabSideBtn) newTabSideBtn.addEventListener('click', () => window.createNewTab());
const boardAddBtn = document.getElementById('btn-board-add');
if (boardAddBtn) boardAddBtn.addEventListener('click', window.addSavedBoard);

const toolPopupBtn = document.getElementById('btn-tool-popup');
if (toolPopupBtn) {
  toolPopupBtn.addEventListener('click', () => window.open('/static/position.html', 'coords', 'width=400,height=480'));
}
const toolSettingsBtn = document.getElementById('btn-tool-settings');
if (toolSettingsBtn) {
  toolSettingsBtn.addEventListener('click', (e) => {
    if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
    openDropdown('settings');
  });
}

const bookmarkLink = document.getElementById('bookmark-link');
if (bookmarkLink) {
  if (typeof window.location === 'object' && window.location && window.location.origin) {
    bookmarkLink.href = window.location.origin + '/';
  }
  bookmarkLink.addEventListener('click', (e) => {
    if (e && typeof e.preventDefault === 'function') e.preventDefault();
    window.toast('Перетащите ярлык на панель закладок браузера или нажмите Ctrl+D');
  });
}
const copyUrlBtn = document.getElementById('btn-copy-url');
if (copyUrlBtn) {
  copyUrlBtn.addEventListener('click', async () => {
    const url = (typeof window.location === 'object' && window.location && window.location.origin)
      ? window.location.origin + '/'
      : 'http://127.0.0.1:5000/';
    try {
      if (typeof navigator === 'object' && navigator && navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(url);
        window.toast('Адрес скопирован: ' + url);
        return;
      }
    } catch {
      // Fallback below
    }
    window.toast('Адрес для стартовой страницы: ' + url);
  });
}

document.getElementById('btn-connect').addEventListener('click', window.connect);
document.getElementById('btn-recover').addEventListener('click', async () => {
  if (!window.confirm('Оси остановлены и положение установки проверено? Сбросить блокировку после ошибки связи?')) return;
  await window.withBusy(async () => {
    try {
      await window.api('/api/recover', { method: 'POST', body: { confirm: true } });
      await window.pollPosition();
      window.toast('Связь с контроллером восстановлена');
    } catch (e) { window.toast(e.message, true); }
  });
});
document.getElementById('btn-apply').addEventListener('click', window.applySettings);
document.getElementById('btn-save').addEventListener('click', window.saveSettings);
document.getElementById('btn-macro-add').addEventListener('click', window.addMacro);
document.getElementById('macro-name').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') window.addMacro();
});
document.getElementById('btn-home').addEventListener('click', window.goHome);
document.getElementById('btn-set-ref').addEventListener('click', window.setReference);
document.getElementById('btn-shutdown-home').addEventListener('click', () => window.shutdown('go_home'));
document.getElementById('btn-shutdown-keep').addEventListener('click', () => window.shutdown('keep_position'));
document.getElementById('btn-popup').addEventListener('click', () => {
  window.open('/static/position.html', 'coords', 'width=400,height=480');
});

if (typeof window.innerWidth === 'number' && window.innerWidth < 1040) {
  setLeftSidebar(false);
  setRightSidebar(false);
}

window.openDropdown = openDropdown;
window.closeDropdowns = closeDropdowns;
window.updateButtons();
window.loadConfig().catch(e => window.toast('Ошибка загрузки настроек: ' + e.message, true));
setInterval(() => { if (!window.AppState.busy) window.pollPosition(); }, 1000);
