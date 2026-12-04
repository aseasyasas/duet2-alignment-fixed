// Рендеринг осей, позиции, настроек, вкладок плат, сохранённых плат и позиций.

const VALID_MICROSTEPS = [1, 2, 4, 8, 16, 32, 64, 128, 256];

function fmt(v) { return Number(v).toString(); }

function calcStepsPerMm(stepAngle, microstepping, screwLead) {
  const a = Number(stepAngle);
  const m = Number(microstepping);
  const l = Number(screwLead);
  if (!(a > 0) || !(m > 0) || !(l > 0)) return 0;
  return Math.round(((360 / a) * m / l) * 10000) / 10000;
}

function tabDotClass(tab) {
  if (tab.connected) return 'tab-dot ok';
  if (tab.statusClass && tab.statusClass.includes('err')) return 'tab-dot err';
  return 'tab-dot';
}

function renderTabs() {
  const state = window.AppState;
  const activeTab = typeof window.getActiveTab === 'function' ? window.getActiveTab() : state.tabs[0];
  const rightLabel = document.getElementById('right-board-label');
  if (rightLabel && activeTab) {
    rightLabel.textContent = activeTab.label + (activeTab.ip ? ` (${activeTab.ip})` : '');
  }

  const bar = document.getElementById('board-tabs');
  if (bar && typeof bar.replaceChildren === 'function') {
    bar.replaceChildren();
    for (const tab of state.tabs) {
      const item = document.createElement('div');
      item.className = 'board-tab' + (tab.id === state.activeTabId ? ' active' : '');
      item.setAttribute('role', 'tab');
      item.setAttribute('aria-selected', tab.id === state.activeTabId ? 'true' : 'false');
      item.addEventListener('click', () => window.switchTab && window.switchTab(tab.id));

      const dot = document.createElement('span');
      dot.className = tabDotClass(tab);
      item.appendChild(dot);

      const label = document.createElement('span');
      label.textContent = tab.label;
      item.appendChild(label);

      if (tab.id !== 'default') {
        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'tab-close';
        closeBtn.setAttribute('data-local', 'true');
        closeBtn.title = 'Закрыть вкладку';
        closeBtn.textContent = '×';
        closeBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (window.closeTab) window.closeTab(tab.id);
        });
        item.appendChild(closeBtn);
      }

      bar.appendChild(item);
    }
  }

  const sideList = document.getElementById('sidebar-tabs-list');
  if (sideList && typeof sideList.replaceChildren === 'function') {
    sideList.replaceChildren();
    for (const tab of state.tabs) {
      const li = document.createElement('li');
      li.className = 'side-tab-item' + (tab.id === state.activeTabId ? ' active' : '');
      li.addEventListener('click', () => window.switchTab && window.switchTab(tab.id));

      const main = document.createElement('div');
      main.className = 'side-tab-main';

      const dot = document.createElement('span');
      dot.className = tabDotClass(tab);
      main.appendChild(dot);

      const text = document.createElement('div');
      text.className = 'side-tab-text';
      const name = document.createElement('span');
      name.className = 'side-tab-name';
      name.textContent = tab.label;
      text.appendChild(name);

      const ip = document.createElement('span');
      ip.className = 'side-tab-ip';
      ip.textContent = (tab.ip || 'IP не указан') + (tab.mock ? ' · демо' : '');
      text.appendChild(ip);

      main.appendChild(text);
      li.appendChild(main);

      if (tab.id !== 'default') {
        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'tab-close';
        closeBtn.setAttribute('data-local', 'true');
        closeBtn.title = 'Закрыть вкладку';
        closeBtn.textContent = '×';
        closeBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (window.closeTab) window.closeTab(tab.id);
        });
        li.appendChild(closeBtn);
      }

      sideList.appendChild(li);
    }
  }
}

function renderSavedBoards() {
  const ul = document.getElementById('saved-boards-list');
  if (!ul || typeof ul.replaceChildren !== 'function') return;
  const boards = window.AppState.savedBoards || [];
  ul.replaceChildren();
  if (!boards.length) {
    const empty = document.createElement('li');
    empty.className = 'side-empty';
    empty.textContent = 'Сохранённых плат пока нет — добавьте ниже.';
    ul.appendChild(empty);
    return;
  }

  for (const b of boards) {
    const li = document.createElement('li');
    li.className = 'saved-board-item';

    const head = document.createElement('div');
    head.className = 'saved-board-head';

    const info = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'saved-board-title';
    title.textContent = b.name;
    info.appendChild(title);

    const meta = document.createElement('div');
    meta.className = 'saved-board-meta';
    meta.appendChild(document.createTextNode(b.ip));
    if (b.has_password) {
      const pw = document.createElement('span');
      pw.className = 'pill';
      pw.textContent = 'Пароль';
      meta.appendChild(pw);
    }
    if (b.mock) {
      const mk = document.createElement('span');
      mk.className = 'pill';
      mk.textContent = 'Демо';
      meta.appendChild(mk);
    }
    info.appendChild(meta);
    head.appendChild(info);

    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'tab-close';
    delBtn.setAttribute('data-local', 'true');
    delBtn.title = 'Удалить плату из списка';
    delBtn.textContent = '✕';
    delBtn.addEventListener('click', () => window.deleteSavedBoard && window.deleteSavedBoard(b.id));
    head.appendChild(delBtn);

    li.appendChild(head);

    const actions = document.createElement('div');
    actions.className = 'saved-board-actions';

    const connBtn = document.createElement('button');
    connBtn.type = 'button';
    connBtn.className = 'primary';
    connBtn.setAttribute('data-local', 'true');
    connBtn.textContent = 'Подключить';
    connBtn.addEventListener('click', () => window.selectSavedBoard && window.selectSavedBoard(b.id, false));
    actions.appendChild(connBtn);

    const tabBtn = document.createElement('button');
    tabBtn.type = 'button';
    tabBtn.className = 'secondary';
    tabBtn.setAttribute('data-local', 'true');
    tabBtn.textContent = '+ Вкладка';
    tabBtn.addEventListener('click', () => window.selectSavedBoard && window.selectSavedBoard(b.id, true));
    actions.appendChild(tabBtn);

    li.appendChild(actions);
    ul.appendChild(li);
  }
  if (typeof window.updateButtons === 'function') {
    window.updateButtons();
  }
}

function makeStepButton(axis, dir, step, label, cls) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'jog-btn ' + cls;
  b.dataset.axis = axis;
  b.dataset.dir = String(dir);
  b.dataset.step = String(step);
  b.textContent = label;
  return b;
}

function makeStepInput(axis, slot, dir, value) {
  const inp = document.createElement('input');
  inp.type = 'number';
  inp.step = 'any';
  inp.min = '0.0001';
  inp.dataset.axis = axis;
  inp.dataset.slot = String(slot);
  inp.dataset.dir = dir;
  inp.value = value;
  return inp;
}

function renderAxes() {
  const config = window.AppState.config;
  const box = document.getElementById('axes');
  box.replaceChildren();
  for (const ax of config.axes) {
    const card = document.createElement('article');
    card.className = 'axis-card';

    const head = document.createElement('div');
    head.className = 'axis-card-head';

    const identity = document.createElement('div');
    identity.className = 'axis-identity';

    const badge = document.createElement('div');
    badge.className = 'axis-badge';
    badge.textContent = ax.letter;
    identity.appendChild(badge);

    const titleWrap = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'axis-title';
    title.textContent = ax.name || ('Ось ' + ax.letter);
    titleWrap.appendChild(title);

    const pills = document.createElement('div');
    pills.className = 'axis-pills';

    const mechPill = document.createElement('span');
    mechPill.className = 'pill';
    const lead = ax.screw_lead_mm ?? 2;
    const spm = ax.steps_per_mm ?? 1600;
    mechPill.textContent = `Винт ${fmt(lead)} мм/об · ${fmt(spm)} шаг/мм`;
    pills.appendChild(mechPill);

    const refPill = document.createElement('span');
    refPill.className = ax.has_endstop ? 'pill endstop' : 'pill';
    refPill.textContent = ax.has_endstop ? 'Концевик' : 'Ручной ноль';
    pills.appendChild(refPill);

    titleWrap.appendChild(pills);
    identity.appendChild(titleWrap);
    head.appendChild(identity);

    const posEl = document.createElement('div');
    posEl.className = 'axis-pos';
    posEl.id = 'pos-' + ax.letter;
    posEl.textContent = '—';
    head.appendChild(posEl);

    card.appendChild(head);

    const steps = (ax.steps && ax.steps.length ? ax.steps : [{ plus: 0.1, minus: 0.1 }]);
    const minusSteps = [...steps].sort((a, b) => Number(b.minus) - Number(a.minus));
    const plusSteps = [...steps].sort((a, b) => Number(a.plus) - Number(b.plus));

    const jogBar = document.createElement('div');
    jogBar.className = 'jog-bar';

    const minusSide = document.createElement('div');
    minusSide.className = 'jog-side minus-side';
    for (const s of minusSteps) {
      minusSide.appendChild(makeStepButton(ax.letter, -1, s.minus, '−' + fmt(s.minus), 'minus'));
    }
    jogBar.appendChild(minusSide);

    const center = document.createElement('div');
    center.className = 'jog-center';
    center.textContent = '◀ мм ▶';
    jogBar.appendChild(center);

    const plusSide = document.createElement('div');
    plusSide.className = 'jog-side plus-side';
    for (const s of plusSteps) {
      plusSide.appendChild(makeStepButton(ax.letter, 1, s.plus, '+' + fmt(s.plus), 'plus'));
    }
    jogBar.appendChild(plusSide);

    card.appendChild(jogBar);
    box.appendChild(card);
  }
  box.querySelectorAll('button[data-axis]').forEach(b => {
    b.addEventListener('click', () => window.moveAxis(b.dataset.axis, Number(b.dataset.dir), Number(b.dataset.step)));
  });
  if (typeof window.updateButtons === 'function') {
    window.updateButtons();
  }
}

function renderPosition() {
  const position = window.AppState.position || {};
  const axesMeta = Object.fromEntries((window.AppState.config?.axes || []).map(a => [a.letter, a.name]));

  for (const { letter } of window.AppState.config?.axes || []) {
    const el = document.getElementById('pos-' + letter);
    if (el) el.textContent = '—';
  }
  for (const [axis, val] of Object.entries(position)) {
    const el = document.getElementById('pos-' + axis);
    if (el) el.textContent = Number(val).toFixed(3) + ' мм';
  }

  const box = document.getElementById('position');
  box.replaceChildren();
  const entries = Object.entries(position);
  if (!entries.length) {
    box.textContent = 'Нет данных';
    return;
  }
  for (const [k, v] of entries) {
    const chip = document.createElement('span');
    chip.className = 'dro-chip';
    if (axesMeta[k]) chip.title = axesMeta[k];

    const axisSpan = document.createElement('span');
    axisSpan.className = 'dro-chip-axis';
    axisSpan.textContent = k;
    chip.appendChild(axisSpan);

    const b = document.createElement('b');
    b.textContent = Number(v).toFixed(3);
    chip.appendChild(b);

    const unit = document.createElement('span');
    unit.textContent = 'мм';
    chip.appendChild(unit);

    box.appendChild(chip);
  }
}

function renderSettings() {
  const config = window.AppState.config;
  const box = document.getElementById('settings');
  box.replaceChildren();

  const table = document.createElement('table');
  const thead = document.createElement('tr');
  [
    'Ось', 'Назначение', 'Шаг винта, мм/об', 'Шаг мотора, °',
    'Деление шага', 'Шагов на 1 мм', 'Ток, мА', 'Макс. скор., мм/мин', 'Концевик',
  ].forEach(h => {
    const th = document.createElement('th');
    th.textContent = h;
    thead.appendChild(th);
  });
  table.appendChild(thead);

  config.axes.forEach((ax, i) => {
    const tr = document.createElement('tr');

    const tdLetter = document.createElement('td');
    tdLetter.textContent = ax.letter;
    tr.appendChild(tdLetter);

    const tdName = document.createElement('td');
    const nameInput = document.createElement('input');
    nameInput.dataset.i = String(i);
    nameInput.dataset.field = 'name';
    nameInput.value = ax.name || '';
    tdName.appendChild(nameInput);
    tr.appendChild(tdName);

    const tdLead = document.createElement('td');
    const leadInput = document.createElement('input');
    leadInput.type = 'number';
    leadInput.step = 'any';
    leadInput.min = '0.05';
    leadInput.setAttribute('list', 'lead-presets');
    leadInput.dataset.i = String(i);
    leadInput.dataset.field = 'screw_lead_mm';
    leadInput.value = ax.screw_lead_mm ?? 2.0;
    tdLead.appendChild(leadInput);
    tr.appendChild(tdLead);

    const tdAngle = document.createElement('td');
    const angleInput = document.createElement('input');
    angleInput.type = 'number';
    angleInput.step = 'any';
    angleInput.min = '0.05';
    angleInput.setAttribute('list', 'angle-presets');
    angleInput.dataset.i = String(i);
    angleInput.dataset.field = 'step_angle_deg';
    angleInput.value = ax.step_angle_deg ?? 1.8;
    tdAngle.appendChild(angleInput);
    tr.appendChild(tdAngle);

    const tdMicro = document.createElement('td');
    const microSelect = document.createElement('select');
    microSelect.dataset.i = String(i);
    microSelect.dataset.field = 'microstepping';
    const currentMicro = Number(ax.microstepping ?? 16);
    VALID_MICROSTEPS.forEach(m => {
      const opt = document.createElement('option');
      opt.value = String(m);
      opt.textContent = m === 16 ? '16× (рек.)' : m + '×';
      if (m === currentMicro) opt.selected = true;
      microSelect.appendChild(opt);
    });
    tdMicro.appendChild(microSelect);
    tr.appendChild(tdMicro);

    const tdSpm = document.createElement('td');
    tdSpm.className = 'spm-readout';
    const updateSpm = () => {
      const spm = calcStepsPerMm(angleInput.value, microSelect.value, leadInput.value);
      tdSpm.textContent = spm > 0 ? fmt(spm) : '—';
    };
    updateSpm();
    leadInput.addEventListener('input', updateSpm);
    angleInput.addEventListener('input', updateSpm);
    microSelect.addEventListener('change', updateSpm);
    tr.appendChild(tdSpm);

    const tdCurrent = document.createElement('td');
    const curInput = document.createElement('input');
    curInput.type = 'number';
    curInput.dataset.i = String(i);
    curInput.dataset.field = 'current_mA';
    curInput.value = ax.current_mA ?? 600;
    tdCurrent.appendChild(curInput);
    tr.appendChild(tdCurrent);

    const tdSpeed = document.createElement('td');
    const spdInput = document.createElement('input');
    spdInput.type = 'number';
    spdInput.dataset.i = String(i);
    spdInput.dataset.field = 'speed_mm_min';
    spdInput.value = ax.speed_mm_min ?? 300;
    tdSpeed.appendChild(spdInput);
    tr.appendChild(tdSpeed);

    const tdEnd = document.createElement('td');
    const endInput = document.createElement('input');
    endInput.type = 'checkbox';
    endInput.dataset.i = String(i);
    endInput.dataset.field = 'has_endstop';
    endInput.checked = !!ax.has_endstop;
    tdEnd.appendChild(endInput);
    tr.appendChild(tdEnd);

    table.appendChild(tr);
  });
  box.appendChild(table);

  const stepsContainer = document.getElementById('steps-editor');
  if (!stepsContainer) return;
  stepsContainer.replaceChildren();

  const grid = document.createElement('div');
  grid.className = 'steps-grid';
  config.axes.forEach((ax) => {
    const steps = (ax.steps && ax.steps.length ? ax.steps : [{ plus: 0.1, minus: 0.1 }]);
    const row = document.createElement('div');
    row.className = 'step-axis-row';

    const label = document.createElement('span');
    label.className = 'step-axis-label';
    label.textContent = ax.letter;
    row.appendChild(label);

    steps.forEach((s, j) => {
      const pair = document.createElement('span');
      pair.className = 'step-pair';

      const minusSign = document.createElement('span');
      minusSign.className = 'sign';
      minusSign.textContent = '−';
      pair.appendChild(minusSign);
      pair.appendChild(makeStepInput(ax.letter, j, 'minus', s.minus));

      const plusSign = document.createElement('span');
      plusSign.className = 'sign';
      plusSign.textContent = '+';
      pair.appendChild(plusSign);
      pair.appendChild(makeStepInput(ax.letter, j, 'plus', s.plus));

      row.appendChild(pair);
    });
    grid.appendChild(row);
  });
  stepsContainer.appendChild(grid);

  stepsContainer.querySelectorAll('input[data-dir]').forEach(inp => {
    inp.addEventListener('input', () => onStepInput(inp));
  });
}

function onStepInput(inp) {
  const sym = document.getElementById('sym');
  if (!sym || !sym.checked) return;
  const axis = inp.dataset.axis;
  const slot = inp.dataset.slot;
  const otherDir = inp.dataset.dir === 'plus' ? 'minus' : 'plus';
  const other = document.querySelector(`input[data-axis="${axis}"][data-slot="${slot}"][data-dir="${otherDir}"]`);
  if (other) other.value = inp.value;
}

function collectSettings() {
  const config = window.AppState.config;
  const axes = config.axes.map((ax, i) => {
    const name = document.querySelector(`[data-i="${i}"][data-field="name"]`).value;
    const screw_lead_mm = Number(document.querySelector(`[data-i="${i}"][data-field="screw_lead_mm"]`).value);
    const step_angle_deg = Number(document.querySelector(`[data-i="${i}"][data-field="step_angle_deg"]`).value);
    const microstepping = Number(document.querySelector(`[data-i="${i}"][data-field="microstepping"]`).value);
    const steps_per_mm = calcStepsPerMm(step_angle_deg, microstepping, screw_lead_mm);
    const current_mA = Number(document.querySelector(`[data-i="${i}"][data-field="current_mA"]`).value);
    const speed_mm_min = Number(document.querySelector(`[data-i="${i}"][data-field="speed_mm_min"]`).value);
    const has_endstop = document.querySelector(`[data-i="${i}"][data-field="has_endstop"]`).checked;
    const steps = (ax.steps || [{ plus: 0.1, minus: 0.1 }]).map((s, j) => {
      const plus = Number(document.querySelector(`input[data-axis="${ax.letter}"][data-slot="${j}"][data-dir="plus"]`).value);
      const minus = Number(document.querySelector(`input[data-axis="${ax.letter}"][data-slot="${j}"][data-dir="minus"]`).value);
      return { plus, minus };
    });
    return {
      ...ax,
      name,
      screw_lead_mm,
      step_angle_deg,
      microstepping,
      steps_per_mm,
      current_mA,
      speed_mm_min,
      has_endstop,
      steps,
    };
  });
  return {
    axes,
    microsteps: Object.fromEntries(axes.map(a => [a.letter, a.microstepping])),
    steps_per_mm: Object.fromEntries(axes.map(a => [a.letter, a.steps_per_mm])),
    currents: Object.fromEntries(axes.map(a => [a.letter, a.current_mA])),
    speeds: Object.fromEntries(axes.map(a => [a.letter, a.speed_mm_min])),
    accelerations: Object.fromEntries(axes.map(a => [a.letter, a.acceleration_mm_s2 ?? 25])),
    jerks: Object.fromEntries(axes.map(a => [a.letter, a.jerk_mm_min ?? 12])),
  };
}

function renderMacros(list) {
  const countEl = document.getElementById('macro-count');
  if (countEl) countEl.textContent = String(list.length);

  const ul = document.getElementById('macros');
  ul.replaceChildren();
  if (!list.length) {
    const empty = document.createElement('li');
    empty.className = 'empty';
    empty.textContent = 'Сохранённых позиций пока нет';
    ul.appendChild(empty);
    return;
  }
  for (const m of list) {
    const li = document.createElement('li');

    const info = document.createElement('div');
    info.className = 'macro-info';

    const title = document.createElement('span');
    title.className = 'macro-title';
    title.textContent = m.name;
    info.appendChild(title);

    const coords = document.createElement('span');
    coords.className = 'macro-coords';
    coords.textContent = Object.entries(m.position || {}).map(([k, v]) => `${k} ${Number(v).toFixed(2)}`).join(' · ');
    info.appendChild(coords);

    li.appendChild(info);

    const actions = document.createElement('div');
    actions.className = 'macro-actions';

    const runBtn = document.createElement('button');
    runBtn.type = 'button';
    runBtn.className = 'primary';
    runBtn.textContent = 'Перейти';
    runBtn.title = 'Перевести оси в эту позицию';
    runBtn.dataset.run = m.name;
    actions.appendChild(runBtn);

    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.textContent = '✕';
    delBtn.className = 'secondary';
    delBtn.title = 'Удалить позицию';
    delBtn.dataset.del = m.name;
    actions.appendChild(delBtn);

    li.appendChild(actions);
    ul.appendChild(li);
  }
  ul.querySelectorAll('button[data-run]').forEach(b => b.addEventListener('click', () => window.runMacro(b.dataset.run)));
  ul.querySelectorAll('button[data-del]').forEach(b => b.addEventListener('click', () => window.deleteMacro(b.dataset.del)));
  if (typeof window.updateButtons === 'function') {
    window.updateButtons();
  }
}

window.renderTabs = renderTabs;
window.renderSavedBoards = renderSavedBoards;
window.renderAxes = renderAxes;
window.renderPosition = renderPosition;
window.renderSettings = renderSettings;
window.renderMacros = renderMacros;
window.collectSettings = collectSettings;
