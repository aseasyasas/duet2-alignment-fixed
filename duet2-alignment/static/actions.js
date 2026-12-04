// Действия пользователя: подвижки, вкладки плат, сохранённые платы и позиции, подключение, ноль и завершение работы.
let positionRequest = null;
let tabCounter = 2;

function syncTabInputsToState() {
  const tab = window.getActiveTab();
  if (!tab) return;
  const ipEl = document.getElementById('ip');
  const pwEl = document.getElementById('password');
  const mockEl = document.getElementById('mock');
  if (ipEl) tab.ip = ipEl.value;
  if (pwEl) tab.password = pwEl.value;
  if (mockEl) tab.mock = !!mockEl.checked;
}

function applyTabToDOM() {
  const tab = window.getActiveTab();
  if (!tab) return;
  const ipEl = document.getElementById('ip');
  const pwEl = document.getElementById('password');
  const mockEl = document.getElementById('mock');
  const badge = document.getElementById('status');
  if (ipEl) ipEl.value = tab.ip || '';
  if (pwEl) pwEl.value = tab.password || '';
  if (mockEl) mockEl.checked = !!tab.mock;
  if (badge) {
    badge.textContent = tab.statusText || 'не подключено';
    badge.className = tab.statusClass || 'badge';
  }
}

async function loadConfig() {
  const config = await api('/api/config');
  window.AppState.config = config;
  window.AppState.savedBoards = config.saved_boards || [];

  const defaultTab = window.AppState.tabs[0];
  if (defaultTab) {
    defaultTab.ip = config.board.ip || '';
    defaultTab.password = config.board.password || '';
    defaultTab.mock = !!config.board.mock;
  }

  applyTabToDOM();
  document.getElementById('feedrate').value = config.defaults.feedrate_mm_min;
  if (typeof window.renderTabs === 'function') window.renderTabs();
  if (typeof window.renderSavedBoards === 'function') window.renderSavedBoards();
  window.renderAxes();
  window.renderSettings();
  window.updateButtons();
  await loadMacros();
}

async function moveAxis(axis, direction, step) {
  await withBusy(async () => {
    try {
      const feedrate = Number(document.getElementById('feedrate').value) || 120;
      await api('/api/move', { method: 'POST', body: { axis, direction, step, feedrate } });
      await pollPosition();
    } catch (e) {
      toast('Ошибка: ' + e.message, true);
    }
  });
}

function resetDisplayedConnection() {
  const tab = window.getActiveTab();
  if (!tab) return;
  tab.generation++;
  positionRequest = null;
  tab.connected = false;
  tab.position = {};
  tab.statusText = 'не подключено';
  tab.statusClass = 'badge';
  window.renderPosition();
  if (typeof window.renderTabs === 'function') window.renderTabs();
}

async function pollPosition() {
  const tab = window.getActiveTab();
  if (!tab || !tab.connected) return;
  if (positionRequest) return positionRequest;
  const targetBoardId = tab.id;
  const generation = tab.generation;
  positionRequest = (async () => {
    try {
      const data = await api('/api/position', { boardId: targetBoardId });
      const targetTab = window.AppState.tabs.find(t => t.id === targetBoardId);
      if (!targetTab || generation !== targetTab.generation) return;
      targetTab.position = data.stale ? {} : (data.position || {});
    } catch {
      const targetTab = window.AppState.tabs.find(t => t.id === targetBoardId);
      if (!targetTab || generation !== targetTab.generation) return;
      targetTab.position = {};
    } finally {
      positionRequest = null;
      if (window.AppState.activeTabId === targetBoardId) {
        window.renderPosition();
      }
    }
  })();
  return positionRequest;
}

async function applySettings() {
  await withBusy(async () => {
    try {
      const s = window.collectSettings();
      await api('/api/settings/apply', {
        method: 'POST',
        body: {
          microsteps: s.microsteps,
          steps_per_mm: s.steps_per_mm,
          currents: s.currents,
          speeds: s.speeds,
          accelerations: s.accelerations,
          jerks: s.jerks,
        },
      });
      toast('Параметры приводов применены к контроллеру');
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function saveSettings() {
  await withBusy(async () => {
    try {
      const s = window.collectSettings();
      const config = { ...window.AppState.config, axes: s.axes };
      await api('/api/config', { method: 'POST', body: config });
      window.AppState.config = config;
      for (const t of window.AppState.tabs) {
        t.generation++;
        t.connected = false;
        t.position = {};
        t.statusText = 'сохранено — подключитесь';
        t.statusClass = 'badge';
      }
      positionRequest = null;
      applyTabToDOM();
      window.renderPosition();
      toast('Конфигурация сохранена');
      if (typeof window.renderTabs === 'function') window.renderTabs();
      window.renderAxes();
      window.renderSettings();
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function loadMacros() {
  try {
    const targetBoardId = window.AppState.activeTabId;
    const list = await api('/api/macros', { boardId: targetBoardId });
    if (window.AppState.activeTabId === targetBoardId) {
      window.renderMacros(list);
      window.updateButtons();
    }
  } catch (e) { toast('Не удалось загрузить позиции: ' + e.message, true); }
}

async function runMacro(name) {
  await withBusy(async () => {
    try {
      const ok = window.confirm(`Перевести оси в сохранённую позицию «${name}»? Убедитесь, что нулевая точка задана и путь свободен.`);
      if (!ok) return;
      await api('/api/macros/run', { method: 'POST', body: { name, confirm: true } });
      toast('Выполняется переход в «' + name + '»');
      setTimeout(pollPosition, 500);
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function deleteMacro(name) {
  await withBusy(async () => {
    try {
      const list = await api('/api/macros');
      const next = list.filter(m => m.name !== name);
      await api('/api/macros', { method: 'POST', body: next });
      window.renderMacros(next);
      toast('Позиция удалена');
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function addMacro() {
  await withBusy(async () => {
    try {
      const nameInput = document.getElementById('macro-name');
      const name = nameInput.value.trim();
      if (!name) { toast('Введите название позиции', true); return; }
      const fresh = await api('/api/position');
      if (fresh.stale) {
        toast('Координаты неактуальны — позиция не сохранена', true);
        return;
      }
      window.AppState.position = fresh.position || {};
      window.renderPosition();
      const list = await api('/api/macros');
      list.push({ name, position: window.AppState.position });
      await api('/api/macros', { method: 'POST', body: list });
      window.renderMacros(list);
      nameInput.value = '';
      toast('Позиция «' + name + '» сохранена');
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function connect() {
  await withBusy(async () => {
    const tab = window.getActiveTab();
    try {
      resetDisplayedConnection();
      const ip = document.getElementById('ip').value;
      const password = document.getElementById('password').value;
      const mock = document.getElementById('mock').checked;
      tab.ip = ip;
      tab.password = password;
      tab.mock = mock;

      const reqBody = { ip, mock, password };
      if (tab.savedBoardId) reqBody.saved_board_id = tab.savedBoardId;

      const res = await api('/api/connect', { method: 'POST', body: reqBody, boardId: tab.id });
      if (tab.id === 'default') {
        const previous = window.AppState.config;
        window.AppState.config = {
          ...previous,
          board: { ...previous.board, ip, mock, password },
        };
      }
      tab.connected = true;
      tab.statusText = res.mock ? 'демо-режим' : (res.firmware ? 'подключено · RRF ' + res.firmware + '.x' : 'подключено');
      tab.statusClass = 'badge ok';
      applyTabToDOM();
      if (typeof window.renderTabs === 'function') window.renderTabs();
      toast(res.mock ? `Демо-режим активен (${tab.label})` : `Контроллер подключён (${tab.label})`);
      if (typeof window.closeDropdowns === 'function') window.closeDropdowns();
      pollPosition();
    } catch (e) {
      tab.connected = false;
      tab.statusText = 'ошибка связи';
      tab.statusClass = 'badge err';
      applyTabToDOM();
      if (typeof window.renderTabs === 'function') window.renderTabs();
      toast('Ошибка подключения: ' + e.message, true);
    }
  });
}

async function switchTab(tabId) {
  if (window.AppState.busy) return;
  if (tabId === window.AppState.activeTabId) return;
  const target = window.AppState.tabs.find(t => t.id === tabId);
  if (!target) return;

  syncTabInputsToState();
  positionRequest = null;
  window.AppState.activeTabId = tabId;
  applyTabToDOM();
  if (typeof window.renderTabs === 'function') window.renderTabs();
  window.renderPosition();
  window.updateButtons();
  await loadMacros();
  if (target.connected) {
    pollPosition();
  }
}

async function createNewTab(preset = null) {
  if (window.AppState.busy) return;
  let id;
  do {
    id = 'board-' + tabCounter++;
  } while (window.AppState.tabs.some(t => t.id === id));

  const label = preset?.name || `Плата ${window.AppState.tabs.length + 1}`;
  const tab = window.createBoardTab(id, label, {
    ip: preset?.ip || '',
    mock: Boolean(preset?.mock),
    savedBoardId: preset?.id || null,
    hasSavedPassword: Boolean(preset?.has_password),
  });
  window.AppState.tabs.push(tab);
  await switchTab(id);
  if (preset) {
    await connect();
  } else if (typeof window.openDropdown === 'function') {
    window.openDropdown('connect');
  }
}

async function closeTab(tabId) {
  if (window.AppState.busy || tabId === 'default') return;
  const idx = window.AppState.tabs.findIndex(t => t.id === tabId);
  if (idx === -1) return;
  try {
    await api('/api/sessions/' + encodeURIComponent(tabId), { method: 'DELETE', boardId: 'default' });
  } catch {
    // Сессия могла ещё не создаваться на сервере.
  }
  window.AppState.tabs.splice(idx, 1);
  if (window.AppState.activeTabId === tabId) {
    window.AppState.activeTabId = 'default';
    applyTabToDOM();
    window.renderPosition();
    window.updateButtons();
    await loadMacros();
  }
  if (typeof window.renderTabs === 'function') window.renderTabs();
}

async function addSavedBoard() {
  await withBusy(async () => {
    try {
      const nameEl = document.getElementById('new-board-name');
      const ipEl = document.getElementById('new-board-ip');
      const pwEl = document.getElementById('new-board-password');
      const mockEl = document.getElementById('new-board-mock');
      const name = nameEl.value.trim();
      const ip = ipEl.value.trim();
      const password = pwEl.value;
      const mock = !!mockEl.checked;
      if (!name) { toast('Введите название платы', true); return; }
      if (!ip) { toast('Введите IP адрес платы', true); return; }
      const res = await api('/api/boards', {
        method: 'POST',
        body: { name, ip, password, mock },
        boardId: 'default',
      });
      window.AppState.savedBoards = res.boards || [];
      if (window.AppState.config) window.AppState.config.saved_boards = window.AppState.savedBoards;
      nameEl.value = '';
      ipEl.value = '';
      pwEl.value = '';
      mockEl.checked = false;
      if (typeof window.renderSavedBoards === 'function') window.renderSavedBoards();
      toast('Плата «' + name + '» добавлена в список');
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function deleteSavedBoard(savedId) {
  await withBusy(async () => {
    try {
      const res = await api('/api/boards/' + encodeURIComponent(savedId), {
        method: 'DELETE',
        boardId: 'default',
      });
      window.AppState.savedBoards = res.boards || [];
      if (window.AppState.config) window.AppState.config.saved_boards = window.AppState.savedBoards;
      if (typeof window.renderSavedBoards === 'function') window.renderSavedBoards();
      toast('Плата удалена из списка');
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function selectSavedBoard(savedId, inNewTab = false) {
  const board = (window.AppState.savedBoards || []).find(b => b.id === savedId);
  if (!board) return;
  if (inNewTab) {
    await createNewTab(board);
    return;
  }
  const tab = window.getActiveTab();
  if (!tab) return;
  tab.label = board.name;
  tab.ip = board.ip;
  tab.password = '';
  tab.mock = !!board.mock;
  tab.savedBoardId = board.id;
  tab.hasSavedPassword = !!board.has_password;
  applyTabToDOM();
  if (typeof window.renderTabs === 'function') window.renderTabs();
  await connect();
}

async function goHome() {
  await withBusy(async () => {
    try {
      const res = await api('/api/home', { method: 'POST', body: {} });
      const end = res.endstop_axes || [];
      const goto = res.goto_axes || [];
      const msg = (end.length ? 'Поиск концевика: ' + end.join(', ') + '. ' : '') + (goto.length ? 'Переход в исходную: ' + goto.join(', ') : '');
      toast(msg || 'Возврат в исходную позицию выполнен');
      if (typeof window.closeDropdowns === 'function') window.closeDropdowns();
      setTimeout(pollPosition, 500);
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function setReference() {
  if (!window.confirm('Принять текущее положение за ноль (0 мм) для осей без концевика? После перезапуска контроллера точку отсчёта потребуется задать снова.')) return;
  await withBusy(async () => {
    try {
      const config = window.AppState.config;
      const axes = (config.axes || []).filter(a => !a.has_endstop).map(a => a.letter);
      if (!axes.length) { toast('Нет осей без концевика', true); return; }
      await api('/api/set_position', { method: 'POST', body: { confirm: true, axes } });
      toast('Нулевая точка задана: ' + axes.join(', '));
      if (typeof window.closeDropdowns === 'function') window.closeDropdowns();
      pollPosition();
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

async function shutdown(mode) {
  const label = mode === 'go_home'
    ? 'Вернуть каретки в исходную позицию и отключить питание двигателей?'
    : 'Запомнить текущее положение как новую исходную точку и отключить питание двигателей?';
  if (!window.confirm(label)) return;
  await withBusy(async () => {
    try {
      await api('/api/shutdown', { method: 'POST', body: { mode } });
      toast(mode === 'go_home'
        ? 'Оси возвращены в исходную позицию, питание двигателей отключено'
        : 'Новая исходная точка сохранена, питание двигателей отключено');
      if (typeof window.closeDropdowns === 'function') window.closeDropdowns();
      if (mode === 'keep_position') await loadMacros();
      setTimeout(pollPosition, 500);
    } catch (e) { toast('Ошибка: ' + e.message, true); }
  });
}

window.loadConfig = loadConfig;
window.moveAxis = moveAxis;
window.pollPosition = pollPosition;
window.applySettings = applySettings;
window.saveSettings = saveSettings;
window.loadMacros = loadMacros;
window.runMacro = runMacro;
window.deleteMacro = deleteMacro;
window.addMacro = addMacro;
window.connect = connect;
window.switchTab = switchTab;
window.createNewTab = createNewTab;
window.closeTab = closeTab;
window.addSavedBoard = addSavedBoard;
window.deleteSavedBoard = deleteSavedBoard;
window.selectSavedBoard = selectSavedBoard;
window.goHome = goHome;
window.setReference = setReference;
window.shutdown = shutdown;
