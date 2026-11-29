// AI Agent Monitoring - page shell (WP-05). No framework, no build step.
// Reads the map from globalThis.AgentMap (WP-06, classic script loaded before
// this module); falls back to a stub that draws nothing.

import {
  createStore, createSource, flattenTree, virtualWindow, attentionList, dimPredicate,
  searchMatches, visibleSessions, idleSummary, isIdleHolding, liveCount, agentDuration,
  formatDuration, formatMB, formatTokens, truncate, familyLabel, normaliseDetail, blankDetail,
  readLaunchParams, chooseSession, sessionLabel, createViewer,
  FAMILY_LABEL, ENTRYPOINT_LABEL, STATUS_GLYPH,
} from './store.js';

const $ = (id) => document.getElementById(id);
const PREF_KEY = 'aam.prefs';
const TOKEN_KEY = 'aam.token';
const SESSION_KEY = 'aam.session';
const HIDDEN = 'hidden';

// ---------------------------------------------------------------- storage (never required)
const safe = {
  get(store, key) { try { return store().getItem(key); } catch (e) { return null; } },
  set(store, key, value) { try { store().setItem(key, value); } catch (e) { /* private window */ } },
};
const local = () => window.localStorage;
const sess = () => window.sessionStorage;

// ---------------------------------------------------------------- token and launch link
// `?t=` and `?session=` are read once, then removed from the address bar.
function takeLaunch() {
  const p = readLaunchParams(window.location.href);
  if (p.had) history.replaceState(null, '', p.clean);
  let token = p.token;
  if (token) safe.set(sess, TOKEN_KEY, token);
  else token = safe.get(sess, TOKEN_KEY);
  return { token: token || '', session: p.session };
}

// ---------------------------------------------------------------- map stub
const StubMap = {
  create() {
    return {
      setGraph() {}, setSelection() {}, setDim() {}, setReducedMotion() {}, setPresentation() {},
      fit() {}, collapseAll() {}, destroy() {},
    };
  },
};

// ---------------------------------------------------------------- helpers
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
const famClass = (prefix, a) => prefix + (FAMILY_LABEL[a && a.family] ? a.family : 'unknown');
const nowSec = () => Date.now() / 1000;
const clock = (t) => (typeof t === 'number'
  ? new Date(t * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '-');

function loadPrefs() {
  try { return JSON.parse(safe.get(local, PREF_KEY) || '{}') || {}; } catch (e) { return {}; }
}
function savePrefs(state) {
  safe.set(local, PREF_KEY, JSON.stringify({ presentation: state.presentation, reducedMotion: state.reducedMotion }));
}

// ---------------------------------------------------------------- boot
function boot() {
  const launch = takeLaunch();
  const token = launch.token;
  if (!token) {
    $('no-token').hidden = false;
    return;
  }
  const prefs = loadPrefs();
  if (prefs.reducedMotion === undefined && window.matchMedia) {
    prefs.reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  }
  const store = createStore(prefs);
  const ui = { tasksOpen: new Set(), rows: [], focusIndex: -1, detailFor: null, detailAbort: null,
    detail: null, lastMinute: -1, autoPicked: false };

  // --- map ---
  const Impl = (globalThis.AgentMap && typeof globalThis.AgentMap.create === 'function') ? globalThis.AgentMap : StubMap;
  let map;
  try {
    map = Impl.create($('map'), {
      onSelect(id) { store.dispatch({ type: 'select', id: id || null }); },
      onHover() {},
      // keep fitted dots and labels clear of the legend (top) and the map buttons (bottom)
      insets() {
        const box = $('map').getBoundingClientRect();
        const tools = document.querySelector('.map-tools'), legend = document.querySelector('.legend');
        const out = { top: 0, right: 0, bottom: 0, left: 0 };
        if (tools && tools.offsetParent) out.bottom = Math.max(0, box.bottom - tools.getBoundingClientRect().top);
        if (legend && legend.offsetParent) out.top = Math.max(0, legend.getBoundingClientRect().bottom - box.top);
        return out;
      },
    });
  } catch (e) {
    map = StubMap.create();
  }
  map.setReducedMotion(store.state.reducedMotion);
  map.setPresentation(store.state.presentation);

  // --- data source ---
  const listeners = [];
  const source = createSource(store, {
    fetch: (u, o) => window.fetch(u, o),
    token,
    setTimeout: (f, ms) => window.setTimeout(f, ms),
    clearTimeout: (t) => window.clearTimeout(t),
    now: () => Date.now(),
    isVisible: () => document.visibilityState === 'visible',
    onVisibility(fn) {
      document.addEventListener('visibilitychange', fn);
      listeners.push(() => document.removeEventListener('visibilitychange', fn));
      return () => document.removeEventListener('visibilitychange', fn);
    },
    onTick: () => minuteTick(),
    EventSource: window.EventSource,
    useStream: true,   // falls back to ETag polling if /api/stream is missing or closes
  });

  // ---------------------------------------------------------------- header
  function renderHeader(s) {
    const n = liveCount(s.sessions);
    $('live-count').textContent = s.sessionsLoaded ? n + ' live session' + (n === 1 ? '' : 's') : '-';
    const attn = attentionList(s.graph);
    $('attn-chip').hidden = attn.length === 0;
    $('attn-n').textContent = String(attn.length);
    const p = $('present-btn');
    p.setAttribute('aria-pressed', String(s.presentation));
    p.textContent = 'Presentation mode: ' + (s.presentation ? 'on' : 'off');
    const rss = $('monitor-rss');
    rss.hidden = typeof s.monitorRssKB !== 'number';
    if (!rss.hidden) rss.textContent = 'monitor ' + formatMB(s.monitorRssKB);
    $('stopped').hidden = !s.stopped;
  }

  // ---------------------------------------------------------------- sessions
  function sessionStateText(x, now) {
    if (x.state === 'working') return 'Working';
    const idle = typeof x.idleSince === 'number' ? formatDuration(now - x.idleSince) : '';
    if (x.state === 'ended') return 'Ended' + (idle ? ' ' + idle + ' ago' : '');
    return 'Idle' + (idle ? ' ' + idle : '');
  }

  function sessionCard(x, s, now) {
    const card = el('div', 'card');
    if (x.id === s.selectedSession) card.classList.add('is-selected');
    if (!x.live) card.classList.add('is-ended');
    const main = el('button', 'card-main');
    main.type = 'button';
    main.setAttribute('aria-pressed', String(x.id === s.selectedSession));
    const r1 = el('span', 'card-row');
    // title as the main line, project below; presentation mode shows the project only (WP-11)
    const label = sessionLabel(x, s.presentation) || 'unknown';
    r1.append(el('span', 'card-name', label), el('span', 'card-tool', ENTRYPOINT_LABEL[x.entrypoint] || 'Unknown'));
    const rows = [r1];
    if (x.project && label !== x.project) rows.push(el('span', 'card-project', x.project));
    const r2 = el('span', 'card-row');
    const st = el('span', 'card-state', sessionStateText(x, now));
    if (x.state === 'working') st.classList.add('is-working');
    if (isIdleHolding(x, now)) st.classList.add('is-flag');
    r2.append(st, el('span', 'card-ram', typeof x.rssKB === 'number' ? formatMB(x.rssKB) : (x.live ? 'RAM unknown' : '-')));
    const bits = [x.agentCount + ' agent' + (x.agentCount === 1 ? '' : 's')];
    if (x.live && x.pid) bits.push('pid ' + x.pid);
    main.append(...rows, r2, el('span', 'card-extra', bits.join(' - ')));
    main.addEventListener('click', () => {
      store.dispatch({ type: 'selectSession', id: x.id });
    });
    card.append(main);
    const tasks = Array.isArray(x.backgroundTasks) ? x.backgroundTasks : [];
    if (tasks.length) {
      const open = ui.tasksOpen.has(x.id);
      const b = el('button', 'card-tasks-btn', (open ? '▾ ' : '▸ ') + tasks.length + ' background task' + (tasks.length === 1 ? '' : 's'));
      b.type = 'button';
      b.setAttribute('aria-expanded', String(open));
      b.addEventListener('click', () => {
        if (ui.tasksOpen.has(x.id)) ui.tasksOpen.delete(x.id); else ui.tasksOpen.add(x.id);
        renderSessions(store.state);
      });
      card.append(b);
      if (open) {
        const ul = el('ul', 'card-tasks');
        for (const t of tasks.slice(0, 50)) ul.append(el('li', null, (t.name || '?') + ' - pid ' + t.pid + ' - ' + formatDuration(t.ageSeconds)));
        card.append(ul);
      }
    }
    return card;
  }

  function toolCard(t) {
    const card = el('div', 'card is-tool');
    const main = el('div', 'card-main');
    const r1 = el('span', 'card-row');
    r1.append(el('span', 'card-name', t.name || '?'), el('span', 'card-tool', 'process view only'));
    const r2 = el('span', 'card-row');
    r2.append(el('span', 'card-state', 'pid ' + t.pid + ' - CPU ' + (typeof t.cpu === 'number' ? t.cpu.toFixed(1) + '%' : '-')),
      el('span', 'card-ram', formatMB(t.rssKB)));
    main.append(r1, r2, el('span', 'card-extra', 'running ' + formatDuration(t.ageSeconds)));
    card.append(main);
    return card;
  }

  function renderSessions(s) {
    const now = nowSec();
    ui.lastMinute = Math.floor(now / 60);
    document.querySelectorAll('[data-sort]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.sort === s.sort)));
    document.querySelectorAll('[data-sfilter]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.sfilter === s.sessionFilter)));
    const idle = idleSummary(s.sessions, now);
    $('idle-line').hidden = idle.count === 0;
    $('idle-line').textContent = 'Idle over 1 h: ' + idle.count + ' holding ' + formatMB(idle.kb);
    const list = visibleSessions(s, now);
    const frag = document.createDocumentFragment();
    for (const x of list) frag.append(sessionCard(x, s, now));
    $('session-list').replaceChildren(frag);
    $('sessions-empty').hidden = !s.sessionsLoaded || s.sessions.length > 0;
    if (s.sessionsLoaded && s.sessions.length && !list.length) {
      $('sessions-empty').hidden = false;
      $('sessions-empty').textContent = 'No sessions idle over 1 h.';
    } else {
      $('sessions-empty').textContent = 'No Claude Code sessions found in ~/.claude/sessions';
    }
    const tf = document.createDocumentFragment();
    for (const t of s.otherTools.slice(0, 50)) tf.append(toolCard(t));
    $('tool-list').replaceChildren(tf);
    $('tools-h').hidden = s.otherTools.length === 0;
  }

  function minuteTick() {
    if (Math.floor(nowSec() / 60) !== ui.lastMinute) renderSessions(store.state);
  }

  // ---------------------------------------------------------------- centre head
  function renderCentre(s) {
    document.querySelectorAll('[data-filter]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.filter === s.filter)));
    const session = s.sessions.find((x) => x.id === s.selectedSession);
    const g = s.graph;
    $('session-title').textContent = session ? (sessionLabel(session, s.presentation) || 'unknown') : (s.selectedSession ? 'Session' : 'Pick a session');
    let line = '';
    if (g) {
      const agents = g.agents.filter((a) => a.kind !== 'main');
      const working = agents.filter((a) => a.status === 'working').length;
      const bits = [agents.length + ' agents', working + ' working', attentionList(g).length + ' need attention',
        (g.workflows || []).length + ' workflows'];
      if (session) bits.push('Claude Code (' + (ENTRYPOINT_LABEL[session.entrypoint] || 'Unknown') + ')');
      if (session && typeof session.rssKB === 'number') bits.push(formatMB(session.rssKB));
      if (!g.live) bits.push('ended');
      line = bits.join(' - ');
    } else if (s.selectedSession) line = 'Loading...';
    $('session-stats').textContent = line;
    const n = s.search.trim() ? searchMatches(g, s.search).length : 0;
    $('search-go').textContent = s.search.trim() ? 'Go (' + n + ')' : 'Go';
    $('map-empty').hidden = !!(g && g.agents.length > 1);
    $('map-empty').textContent = s.selectedSession ? (g ? 'No agents in this session yet' : 'Loading...') : 'Pick a session';
    $('agent-total').textContent = g ? '- ' + Math.max(0, g.agents.length - 1) : '';
    $('motion-btn').setAttribute('aria-pressed', String(s.reducedMotion));
    $('motion-btn').textContent = 'Reduced motion: ' + (s.reducedMotion ? 'on' : 'off');
  }

  // ---------------------------------------------------------------- tree (virtualised)
  const tree = $('tree');
  const spacer = $('tree-spacer');
  const pool = [];   // bounded: grows only to the visible window size
  let rowH = 34;
  let dim = null;
  let rafPending = false;

  function readRowHeight() {
    const v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--row-h'));
    rowH = v > 0 ? v : 34;
  }

  function makeRow() {
    const b = el('button', 'row');
    b.type = 'button';
    b.tabIndex = -1;
    b.append(el('span', 'row-glyph'), el('span', 'row-label'), el('span', 'row-tag'), el('span', 'row-right'));
    b.addEventListener('click', () => rowClick(Number(b.dataset.index)));
    tree.append(b);
    return b;
  }

  function fillRow(b, row, index, s) {
    const [glyph, label, tag, right] = b.children;
    b.dataset.index = String(index);
    b.style.transform = 'translateY(' + index * rowH + 'px)';
    b.style.paddingLeft = (8 + row.depth * 14) + 'px';
    let cls = 'row', g = '', gcls = 'row-glyph', lab = '', t = '', tcls = 'row-tag', r = '';
    b.removeAttribute('aria-expanded');
    b.setAttribute('aria-pressed', 'false');
    if (row.type === 'attn-head') {
      cls += ' is-head is-attn'; g = '⚠'; gcls += ' is-hot'; lab = 'Needs attention - ' + row.count;
    } else if (row.type === 'group') {
      cls += ' is-head'; lab = row.label + ' - ' + row.count;
    } else if (row.type === 'phase') {
      cls += ' is-head'; lab = row.label; r = row.done + '/' + row.total;
    } else if (row.type === 'workflow') {
      const w = row.workflow;
      cls += ' is-wf'; g = row.open ? '▾' : '▸';
      lab = 'wf ' + row.ord + ': ' + (w.name || w.id);
      t = (row.failed ? '✕' + row.failed + ' ' : '') + (row.quiet ? '!' + row.quiet : '');
      tcls += ' tag-hot';
      r = (w.done || 0) + '/' + (w.total || 0);
      b.setAttribute('aria-expanded', String(row.open));
      b.setAttribute('aria-pressed', String(s.selection === w.id));
      if (dim && !(w.agentIds || []).some((id) => { const a = agentIndex.get(id); return a && dim(a); })) cls += ' is-dim';
    } else {
      const a = row.agent;
      g = STATUS_GLYPH[a.status] || '?';
      if (a.status === 'failed' || a.status === 'quiet') gcls += ' is-hot';
      else if (a.status === 'working') gcls += ' is-working';
      // the main agent's name is the session title, or the project in presentation mode (viewGraph)
      lab = a.kind === 'main' ? truncate(a.name || 'main session', 60) + (a.status === 'idle' ? ' (idle)' : '') : truncate(a.name || a.id, 60);
      if (a.status === 'abandoned') lab += ' (abandoned)';
      t = familyLabel(a); tcls += ' ' + famClass('tag-', a);
      r = a.status === 'waiting' ? '-' : formatDuration(agentDuration(a, nowSec()));
      if (row.type === 'main') cls += ' is-wf';
      b.setAttribute('aria-pressed', String(s.selection === a.id));
      if (dim && !dim(a)) cls += ' is-dim';
    }
    b.className = cls;
    glyph.className = gcls; glyph.textContent = g;
    label.textContent = lab;
    tag.className = tcls; tag.textContent = t;
    right.textContent = r;
    b.setAttribute('aria-label', [lab, t, a11yStatus(row), r].filter(Boolean).join(', '));
    b.tabIndex = index === ui.focusIndex ? 0 : -1;
  }

  function a11yStatus(row) {
    return row.agent ? row.agent.status : '';
  }

  let agentIndex = new Map();

  function renderTreeWindow() {
    rafPending = false;
    const s = store.state;
    const rows = ui.rows;
    spacer.style.height = rows.length * rowH + 'px';
    $('tree-empty').hidden = !(s.graph && rows.length <= 1) || !s.selectedSession;
    if (!s.selectedSession) $('tree-empty').hidden = true;
    const { start, end } = virtualWindow(tree.scrollTop, tree.clientHeight || 380, rowH, rows.length);
    const need = end - start;
    while (pool.length < need) pool.push(makeRow());
    for (let i = 0; i < pool.length; i++) {
      const b = pool[i];
      if (i < need) { b.hidden = false; fillRow(b, rows[start + i], start + i, s); } else b.hidden = true;
    }
  }

  function scheduleTree() {
    if (rafPending) return;
    rafPending = true;
    window.requestAnimationFrame(renderTreeWindow);
  }

  function rebuildTree(s) {
    ui.rows = flattenTree(s);
    agentIndex = new Map(((s.graph && s.graph.agents) || []).map((a) => [a.id, a]));
    dim = dimPredicate(s);
    if (ui.focusIndex >= ui.rows.length) ui.focusIndex = ui.rows.length - 1;
    if (ui.focusIndex < 0 && ui.rows.length) ui.focusIndex = 0;   // one row is always tabbable
    renderTreeWindow();
  }

  function scrollRowIntoView(index) {
    if (index < 0) return;
    const top = index * rowH;
    if (top < tree.scrollTop) tree.scrollTop = top;
    else if (top + rowH > tree.scrollTop + tree.clientHeight) tree.scrollTop = top + rowH - tree.clientHeight;
  }

  function rowIndexOf(id) {
    // prefer the row in its own place over the pinned attention copy
    let found = -1;
    for (let i = 0; i < ui.rows.length; i++) {
      const r = ui.rows[i];
      if (r.id === id) { found = i; if (!r.key.startsWith('att:')) return i; }
    }
    return found;
  }

  function rowClick(index) {
    const row = ui.rows[index];
    if (!row) return;
    ui.focusIndex = index;
    const s = store.state;
    if (row.type === 'attn-head') {
      const first = attentionList(s.graph)[0];
      if (first) store.dispatch({ type: 'select', id: first.id });
    } else if (row.type === 'workflow') {
      store.dispatch({ type: 'toggleWorkflow', id: row.id });
      store.dispatch({ type: 'select', id: row.id });
    } else if (row.type === 'phase') {
      store.dispatch({ type: 'select', id: row.workflowId });
    } else if (row.id) {
      store.dispatch({ type: 'select', id: row.id });
    }
  }

  tree.addEventListener('scroll', scheduleTree, { passive: true });
  tree.addEventListener('keydown', (e) => {
    const n = ui.rows.length;
    if (!n) return;
    let i = ui.focusIndex < 0 ? 0 : ui.focusIndex;
    const row = ui.rows[i];
    if (e.key === 'ArrowDown') i = Math.min(n - 1, i + 1);
    else if (e.key === 'ArrowUp') i = Math.max(0, i - 1);
    else if (e.key === 'Home') i = 0;
    else if (e.key === 'End') i = n - 1;
    else if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && row && row.type === 'workflow') {
      if ((e.key === 'ArrowRight') !== row.open) store.dispatch({ type: 'toggleWorkflow', id: row.id });
      e.preventDefault();
      return;
    } else return;
    e.preventDefault();
    ui.focusIndex = i;
    scrollRowIntoView(i);
    renderTreeWindow();
    const b = pool.find((x) => !x.hidden && Number(x.dataset.index) === i);
    if (b) b.focus();
  });
  tree.addEventListener('focus', () => {
    // Tab into the list lands on the selected row, else the first
    if (ui.focusIndex < 0) ui.focusIndex = 0;
    renderTreeWindow();
    const b = pool.find((x) => !x.hidden && Number(x.dataset.index) === ui.focusIndex);
    if (b) b.focus();
  });

  // ---------------------------------------------------------------- detail
  function stat(k, v) {
    const s = el('span', 'stat');
    s.append(el('span', 'stat-k', k), el('span', 'stat-v', v == null || v === '' ? '-' : String(v)));
    s.lastChild.title = s.lastChild.textContent;
    return s;
  }

  function dropDetail() {
    if (ui.detailAbort) ui.detailAbort.abort();
    ui.detailAbort = null;
    ui.detail = null;
    ui.detailFor = null;
  }

  function fetchDetail(s) {
    const id = s.selection;
    const g = s.graph;
    const isAgent = id && g && g.agents.some((a) => a.id === id);
    if (!isAgent || s.presentation) { dropDetail(); return; }   // no text fetched in presentation mode
    if (ui.detailFor === id) return;
    dropDetail();
    ui.detailFor = id;
    ui.detail = { loading: true };
    const ctl = typeof AbortController === 'function' ? new AbortController() : null;
    ui.detailAbort = ctl;
    const url = '/api/agent?session=' + encodeURIComponent(s.selectedSession) + '&agent=' + encodeURIComponent(id);
    window.fetch(url, { headers: { 'X-Token': token }, cache: 'no-store', signal: ctl ? ctl.signal : undefined })
      .then((r) => (r.ok ? r.json().then(normaliseDetail) : { unavailable: true }))
      .catch((e) => (e && e.name === 'AbortError' ? null : { unavailable: true }))
      .then((d) => {
        if (!d || ui.detailFor !== id) return;
        ui.detail = d;
        renderDetail(ui.view);
      });
  }

  function peerName(id) {
    const a = agentIndex.get(id);
    if (!a) return id === 'main' ? 'main session' : id;
    return truncate(a.name || (a.kind === 'main' ? 'main session' : a.id), 40);
  }

  function setText(node, text, hidden) {
    node.textContent = hidden ? HIDDEN : (text || '-');
    node.classList.toggle('is-hidden', !!hidden);
  }

  function renderDetail(s) {
    const g = s.graph;
    const id = s.selection;
    const agent = g && id ? g.agents.find((a) => a.id === id) : null;
    const wf = g && id && !agent ? (g.workflows || []).find((w) => w.id === id) : null;
    $('detail-empty').hidden = !!(agent || wf);
    $('detail-body').hidden = !(agent || wf);
    if (!agent && !wf) {
      // drop every shown text node, not just hide it (spec 4.5)
      blankDetail([$('d-name'), $('d-stats'), $('d-task'), $('d-steps'), $('d-result'), $('d-msgs')]);
      return;
    }
    const grid = $('d-stats');
    const stats = [];
    const textBlocks = document.querySelectorAll('#detail-body .d-block');
    if (wf) {
      const members = (wf.agentIds || []).map((x) => agentIndex.get(x)).filter(Boolean);
      const count = (st) => members.filter((a) => a.status === st).length;
      const ord = (g.workflows || []).indexOf(wf) + 1;
      $('d-name').textContent = 'wf ' + ord + ': ' + (wf.name || wf.id);
      $('d-dot').className = 'dot fam-other';
      stats.push(stat('Agents', wf.total), stat('Done', wf.done), stat('Working', count('working')),
        stat('Quiet', count('quiet')), stat('Failed', count('failed')), stat('Phases', (wf.phases || []).length));
      textBlocks.forEach((b) => { b.hidden = true; });
      grid.replaceChildren(...stats);
      return;
    }
    textBlocks.forEach((b) => { b.hidden = false; });
    const a = agent;
    const now = nowSec();
    $('d-name').textContent = a.name || (a.kind === 'main' ? 'main session' : a.id);
    $('d-dot').className = 'dot ' + famClass('fam-', a);
    const parent = a.parentId ? agentIndex.get(a.parentId) : null;
    const w = a.workflowId ? (g.workflows || []).find((x) => x.id === a.workflowId) : null;
    const tk = a.tokens || {};
    stats.push(
      stat('Model', familyLabel(a) + (a.model && a.model !== 'unknown' ? ' (' + a.model + ')' : '')),
      stat('Status', (STATUS_GLYPH[a.status] || '') + ' ' + a.status),
      stat('Type', a.type),
      stat('Started', clock(a.startedAt)),
      stat('Duration', a.status === 'waiting' ? '-' : formatDuration(agentDuration(a, now))),
      stat('Last activity', typeof a.lastActivity === 'number' ? formatDuration(now - a.lastActivity) + ' ago' : '-'),
      stat('Tokens in', formatTokens(tk.in)), stat('Tokens out', formatTokens(tk.out)),
      stat('Cache read', formatTokens(tk.cacheRead)), stat('Cache write', formatTokens(tk.cacheWrite)),
      stat('Parent', parent ? (parent.name || (parent.kind === 'main' ? 'main session' : parent.id)) : '-'),
      stat('Workflow', w ? (w.name || w.id) + (a.phase ? ' / ' + a.phase : '') : (a.kind === 'main' ? '-' : 'direct')),
    );
    grid.replaceChildren(...stats);

    const hide = s.presentation;
    const d = ui.detailFor === a.id ? ui.detail : null;
    const pending = d && d.loading ? 'Loading...' : (d && d.unavailable ? 'Not available' : '-');
    setText($('d-task'), d && !d.loading && !d.unavailable ? d.task : pending, hide);
    setText($('d-result'), d && !d.loading && !d.unavailable ? d.result : pending, hide);
    const steps = $('d-steps');
    const msgs = $('d-msgs');
    steps.classList.toggle('is-hidden', hide);
    msgs.classList.toggle('is-hidden', hide);
    if (hide) {
      steps.replaceChildren(el('li', null, HIDDEN));
      msgs.replaceChildren(el('li', null, HIDDEN));
    } else {
      const sl = d && d.steps && d.steps.length ? d.steps.map((x) => el('li', null, (x.tool ? x.tool + ': ' : '') + (x.text || ''))) : [el('li', null, pending)];
      steps.replaceChildren(...sl);
      const ml = d && d.messages && d.messages.length
        ? d.messages.map((m) => el('li', null, (m.dir === 'received' ? 'from ' : m.dir === 'sent' ? 'to ' : '')
          + (m.peer ? peerName(m.peer) + ': ' : '') + m.summary + (m.count > 1 ? ' (×' + m.count + ')' : '')))
        : [el('li', null, d && !d.loading && !d.unavailable ? 'None' : pending)];
      msgs.replaceChildren(...ml);
    }
  }

  // ---------------------------------------------------------------- store -> view
  const emptyGraph = { session: null, live: false, agents: [], edges: [], workflows: [] };

  // Everything below reads the view state: its graph has the main agent named
  // by sessionLabel(), so presentation mode never shows a title (WP-11).
  const view = createViewer();
  ui.view = view(store.state);
  store.subscribe((raw, rawPrev, action) => {
    const prev = ui.view;
    const s = view(raw);
    ui.view = s;
    if (s.presentation !== prev.presentation || s.reducedMotion !== prev.reducedMotion) savePrefs(s);
    if (s.presentation !== prev.presentation) map.setPresentation(s.presentation);
    if (s.reducedMotion !== prev.reducedMotion) map.setReducedMotion(s.reducedMotion);
    if (s.graph !== prev.graph) map.setGraph(s.graph || emptyGraph);
    const dimChanged = s.filter !== prev.filter || s.search !== prev.search;
    if (dimChanged || s.graph !== prev.graph) map.setDim(dimPredicate(s));
    if (s.selection !== prev.selection) map.setSelection(s.selection);
    if (s.selectedSession !== prev.selectedSession) {
      dropDetail();
      tree.scrollTop = 0;
      ui.focusIndex = -1;
      safe.set(sess, SESSION_KEY, s.selectedSession || '');
    }

    renderHeader(s);
    if (s.sessions !== prev.sessions || s.otherTools !== prev.otherTools || s.sort !== prev.sort
      || s.sessionFilter !== prev.sessionFilter || s.selectedSession !== prev.selectedSession
      || s.presentation !== prev.presentation) renderSessions(s);
    renderCentre(s);
    if (s.graph !== prev.graph || s.expanded !== prev.expanded || dimChanged || s.selection !== prev.selection) rebuildTree(s);
    if (s.selection !== prev.selection || s.presentation !== prev.presentation || s.graph !== prev.graph) {
      fetchDetail(s);
      renderDetail(s);
    }
    if (s.selection !== prev.selection) {
      // after the detail panel has taken its height, so the row lands in view
      const i = rowIndexOf(s.selection);
      if (i >= 0) { ui.focusIndex = i; scrollRowIntoView(i); renderTreeWindow(); }
    }
    if (action.type === 'sessions' && !ui.autoPicked) autoPick(s);
  });

  // Open the session the launch link asked for, else this tab's last one, else the most recent live one.
  function autoPick(s) {
    ui.autoPicked = true;
    if (s.selectedSession) return;
    const pick = chooseSession(s, { wanted: launch.session, last: safe.get(sess, SESSION_KEY) || '' }, nowSec());
    if (pick) store.dispatch({ type: 'selectSession', id: pick });
  }

  // ---------------------------------------------------------------- controls
  document.querySelectorAll('[data-sort]').forEach((b) => b.addEventListener('click', () => store.dispatch({ type: 'sort', value: b.dataset.sort })));
  document.querySelectorAll('[data-sfilter]').forEach((b) => b.addEventListener('click', () => store.dispatch({ type: 'sessionFilter', value: b.dataset.sfilter })));
  document.querySelectorAll('[data-filter]').forEach((b) => b.addEventListener('click', () => store.dispatch({ type: 'filter', value: b.dataset.filter })));
  $('present-btn').addEventListener('click', () => store.dispatch({ type: 'presentation', value: !store.state.presentation }));
  $('motion-btn').addEventListener('click', () => store.dispatch({ type: 'reducedMotion', value: !store.state.reducedMotion }));
  $('attn-chip').addEventListener('click', () => {
    const first = attentionList(store.state.graph)[0];
    if (first) store.dispatch({ type: 'select', id: first.id });
  });
  $('fit-btn').addEventListener('click', () => map.fit());
  // extras the map offers beyond the contract; buttons hide if the map lacks them
  const extra = (name, btn, fn) => {
    if (typeof map[name] !== 'function') { $(btn).hidden = true; return; }
    $(btn).addEventListener('click', fn);
  };
  extra('zoomIn', 'zoom-in', () => map.zoomIn());
  extra('zoomOut', 'zoom-out', () => map.zoomOut());
  store.subscribe((s, prev) => {
    if (s.expanded !== prev.expanded && typeof map.expand === 'function') {
      for (const id of Object.keys(s.expanded)) if (s.expanded[id] && !prev.expanded[id]) map.expand(id);
    }
  });
  $('collapse-btn').addEventListener('click', () => { map.collapseAll(); store.dispatch({ type: 'collapseAll' }); });
  const search = $('search');
  search.addEventListener('input', () => store.dispatch({ type: 'search', value: search.value }));
  const goFirst = () => {
    const first = searchMatches(ui.view.graph, store.state.search, 1)[0];
    if (first) store.dispatch({ type: 'select', id: first.id });
  };
  $('search-go').addEventListener('click', goFirst);
  search.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); goFirst(); }
  });
  document.addEventListener('keydown', (e) => {
    const t = e.target;
    const typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    if (e.key === '/' && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      search.focus();
      search.select();
    } else if (e.key === 'Escape') {
      if (typing && t === search && search.value) return;   // the search box clears itself first
      if (typing) t.blur();
      store.dispatch({ type: 'select', id: null });
    }
  });
  if (window.matchMedia) {
    const mq = window.matchMedia('(pointer: coarse)');
    const onMq = () => { readRowHeight(); renderTreeWindow(); };
    if (mq.addEventListener) mq.addEventListener('change', onMq);
  }
  window.addEventListener('resize', scheduleTree, { passive: true });

  readRowHeight();
  renderHeader(store.state);
  renderSessions(store.state);
  renderCentre(store.state);
  rebuildTree(store.state);
  renderDetail(store.state);
  map.setGraph(emptyGraph);

  // for tests and debugging in the console only
  window.__aam = { store, source, map, rows: () => ui.rows.length, domRows: () => pool.length };
}

boot();
