(() => {
  function createBoardTab(id, label, overrides = {}) {
    return {
      id,
      label,
      ip: overrides.ip || '',
      password: overrides.password || '',
      mock: Boolean(overrides.mock),
      savedBoardId: overrides.savedBoardId || null,
      hasSavedPassword: Boolean(overrides.hasSavedPassword),
      connected: false,
      statusText: 'не подключено',
      statusClass: 'badge',
      position: {},
      generation: 0,
    };
  }

  const state = {
    config: null,
    tabs: [createBoardTab('default', 'Основная плата')],
    activeTabId: 'default',
    savedBoards: [],
    leftOpen: true,
    leftView: 'boards',
    rightOpen: true,
    busy: false,
  };

  function getActiveTab() {
    return state.tabs.find(t => t.id === state.activeTabId) || state.tabs[0];
  }

  Object.defineProperty(state, 'connected', {
    enumerable: true,
    get() { return Boolean(getActiveTab()?.connected); },
    set(v) { const t = getActiveTab(); if (t) t.connected = Boolean(v); },
  });

  Object.defineProperty(state, 'position', {
    enumerable: true,
    get() { return getActiveTab()?.position || {}; },
    set(v) { const t = getActiveTab(); if (t) t.position = v || {}; },
  });

  window.AppState = state;
  window.getActiveTab = getActiveTab;
  window.createBoardTab = createBoardTab;
  let toastTimer;

  window.api = async (url, { method = 'GET', body, boardId } = {}) => {
    const options = { method, cache: 'no-store' };
    const headers = {};
    const targetBoard = boardId || state.activeTabId || 'default';
    if (targetBoard && targetBoard !== 'default') {
      headers['X-Board-Id'] = targetBoard;
    }
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    if (Object.keys(headers).length) {
      options.headers = headers;
    }
    const response = await fetch(url, options);
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error('Некорректный ответ сервера (HTTP ' + response.status + ')');
    }
    if (!response.ok || data?.ok === false) {
      throw new Error(data?.error || 'HTTP ' + response.status);
    }
    return data;
  };

  window.toast = (message, error = false) => {
    const el = document.getElementById('toast');
    el.textContent = message;
    el.className = error ? 'show error' : 'show';
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.className = ''; }, error ? 8000 : 3200);
  };

  const localIds = new Set([
    'btn-connect', 'btn-save', 'btn-popup',
    'dd-btn-connect', 'dd-btn-power', 'dd-btn-shutdown', 'dd-btn-settings',
    'btn-toggle-right', 'act-boards', 'act-tools',
    'btn-collapse-left', 'btn-collapse-left-tools', 'btn-collapse-right',
    'btn-new-tab', 'btn-new-tab-side', 'btn-board-add',
    'btn-tool-popup', 'btn-tool-settings', 'btn-copy-url',
  ]);

  window.updateButtons = () => {
    for (const btn of document.querySelectorAll('button')) {
      const isTriggerOrClose = btn.hasAttribute('data-local');
      const local = localIds.has(btn.id) || isTriggerOrClose || btn.hasAttribute('data-del');
      const needsConfig = !isTriggerOrClose;
      btn.disabled = state.busy || (needsConfig && !state.config) || (!local && !state.connected);
    }
    const hint = document.getElementById('connect-hint');
    if (hint && hint.classList) {
      hint.classList.toggle('hidden', !!state.connected);
    }
  };

  window.withBusy = async (action) => {
    if (state.busy) return;
    state.busy = true;
    window.updateButtons();
    try {
      return await action();
    } finally {
      state.busy = false;
      window.updateButtons();
    }
  };
})();
