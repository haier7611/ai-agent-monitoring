// AI Agent Monitoring - page store (WP-05).
//
// Pure state + reducers + derived lists (tree rows, attention list, search,
// filters, session sorting) and the data source (ETag polling now, SSE
// /api/stream once the server has it). No DOM access here except through the
// injected `env` of the data source, so `node --test tests/js/` covers it.
//
// Text from /api/agent (task, steps, result, messages) is never put in the
// store: app.js holds it only while that agent is selected.

export const FAMILY_LABEL = {
  opus: 'Opus', fable: 'Fable', sonnet: 'Sonnet', haiku: 'Haiku', other: 'Other', unknown: 'Unknown',
};
export const ENTRYPOINT_LABEL = { vscode: 'VS Code', cli: 'CLI', desktop: 'Desktop', unknown: 'Unknown' };
export const STATUS_GLYPH = {
  working: '●', quiet: '!', failed: '✕', waiting: '○', done: '✓', abandoned: '-', idle: '◦',
};
export const IDLE_FLAG_SECONDS = 3600;
export const CLUSTER_THRESHOLD = 8;      // spec 4.4: workflows over 8 agents start collapsed
export const MAX_SESSION_CARDS = 200;    // DOM bound for the session column
export const MAX_ATTENTION_ROWS = 200;   // pinned group bound (the rest stays in its workflow)

// ---------------------------------------------------------------- state

export function initialState(saved = {}) {
  return {
    sessions: [],
    otherTools: [],
    ramKnown: true,
    sessionsLoaded: false,
    selectedSession: null,
    graph: null,             // the /api/graph JSON of the selected session
    selection: null,         // agent id or workflow id
    filter: 'all',           // all | attention | working
    search: '',
    sort: 'recent',          // recent | ram
    sessionFilter: 'all',    // all | idle
    expanded: {},            // workflowId -> bool (tree), set when the user toggles
    presentation: !!saved.presentation,
    reducedMotion: !!saved.reducedMotion,
    monitorRssKB: null,
    stopped: false,          // stream/poll down for over 10 s
  };
}

export function reduce(state, action) {
  switch (action.type) {
    case 'sessions': {
      const p = action.payload || {};
      return {
        ...state,
        sessions: Array.isArray(p.sessions) ? p.sessions : [],
        otherTools: Array.isArray(p.otherTools) ? p.otherTools : [],
        ramKnown: p.ramKnown !== false,
        sessionsLoaded: true,
      };
    }
    case 'sessionsDelta':
      return { ...state, ...applySessionsDelta(state, action.delta), sessionsLoaded: true };
    case 'selectSession':
      if (action.id === state.selectedSession) return state;
      return { ...state, selectedSession: action.id, graph: null, selection: null, expanded: {} };
    case 'graph':
      if (!action.graph || action.graph.session !== state.selectedSession) return state;
      return { ...state, graph: action.graph };
    case 'graphDelta':
      if (!state.graph || (action.delta.session && action.delta.session !== state.selectedSession)) return state;
      return { ...state, graph: applyGraphDelta(state.graph, action.delta) };
    case 'select': {
      const id = action.id || null;
      if (id === state.selection) return state;
      let expanded = state.expanded;
      const wf = id && workflowOf(state.graph, id);
      if (wf && !isExpanded(state, wf)) expanded = { ...expanded, [wf.id]: true };
      return { ...state, selection: id, expanded };
    }
    case 'toggleWorkflow': {
      const wf = (state.graph && state.graph.workflows || []).find((w) => w.id === action.id);
      if (!wf) return state;
      return { ...state, expanded: { ...state.expanded, [wf.id]: !isExpanded(state, wf) } };
    }
    case 'collapseAll': {
      const expanded = {};
      for (const w of (state.graph && state.graph.workflows) || []) expanded[w.id] = false;
      return { ...state, expanded };
    }
    case 'filter':
      return { ...state, filter: ['all', 'attention', 'working'].includes(action.value) ? action.value : 'all' };
    case 'search':
      return { ...state, search: String(action.value || '').slice(0, 100) };
    case 'sort':
      return { ...state, sort: action.value === 'ram' ? 'ram' : 'recent' };
    case 'sessionFilter':
      return { ...state, sessionFilter: action.value === 'idle' ? 'idle' : 'all' };
    case 'presentation':
      return { ...state, presentation: !!action.value };
    case 'reducedMotion':
      return { ...state, reducedMotion: !!action.value };
    case 'monitorRss':
      return { ...state, monitorRssKB: typeof action.value === 'number' ? action.value : null };
    case 'stopped':
      return state.stopped === !!action.value ? state : { ...state, stopped: !!action.value };
    default:
      return state;
  }
}

export function createStore(saved) {
  let state = initialState(saved);
  const subs = new Set();
  return {
    get state() { return state; },
    dispatch(action) {
      const prev = state;
      state = reduce(state, action);
      if (state !== prev) subs.forEach((fn) => fn(state, prev, action));
    },
    subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
}

// ---------------------------------------------------------------- deltas

function mergeById(list, changed, removed, key) {
  if (!changed && !removed) return list;
  const gone = new Set((removed || []).map((r) => (r && typeof r === 'object' ? key(r) : r)));
  const out = [];
  const index = new Map();
  for (const item of list) {
    const k = key(item);
    if (gone.has(k)) continue;
    index.set(k, out.length);
    out.push(item);
  }
  for (const item of changed || []) {
    const k = key(item);
    if (index.has(k)) out[index.get(k)] = item;
    else { index.set(k, out.length); out.push(item); }
  }
  return out;
}

export const edgeKey = (e) => e.from + '|' + e.to + '|' + e.kind;

function part(delta, name) {
  const p = delta && delta[name];
  if (!p) return [null, null];
  if (Array.isArray(p)) return [p, null];
  return [p.changed || null, p.removed || null];
}

export function applySessionsDelta(state, delta) {
  const d = delta || {};
  const [changed, removed] = part(d, 'sessions');
  let sessions = mergeById(state.sessions, changed, removed, (s) => s.id);
  if (Array.isArray(d.sessionOrder)) {
    const rank = new Map(d.sessionOrder.map((id, i) => [id, i]));
    sessions = sessions.slice().sort((a, b) => (rank.has(a.id) ? rank.get(a.id) : 1e9) - (rank.has(b.id) ? rank.get(b.id) : 1e9));
  }
  const out = { sessions };
  if (Array.isArray(d.otherTools)) out.otherTools = d.otherTools;
  if (typeof d.ramKnown === 'boolean') out.ramKnown = d.ramKnown;
  return out;
}

export function applyGraphDelta(graph, delta) {
  const [ac, ar] = part(delta, 'agents');
  const [ec, er] = part(delta, 'edges');
  const [wc, wr] = part(delta, 'workflows');
  const next = {
    ...graph,
    agents: mergeById(graph.agents || [], ac, ar, (a) => a.id),
    edges: mergeById(graph.edges || [], ec, er, edgeKey),
    workflows: mergeById(graph.workflows || [], wc, wr, (w) => w.id),
  };
  if (typeof delta.live === 'boolean') next.live = delta.live;
  return next;
}

// Single adapter from the SSE stream (spec 4.6, WP-04) to store actions.
// `snapshot` = the /api/sessions body (sessions, otherTools, ramKnown) plus
// `graph` (the /api/graph body or null) and `monitor: {rssKB}`.
// `delta` = only what changed: `sessions: {changed, removed}`, `sessionOrder`,
// `otherTools`, `ramKnown`, `graph: {session, live?, agents|workflows|edges:
// {changed, removed}}` (removed edges as {from, to, kind}), `monitor`.
export function streamEventToActions(type, data) {
  const actions = [];
  if (!data || typeof data !== 'object') return actions;
  if (type === 'snapshot') {
    if (Array.isArray(data.sessions)) actions.push({ type: 'sessions', payload: data });
    if (data.graph) actions.push({ type: 'graph', graph: data.graph });
  } else if (type === 'delta') {
    if (data.sessions || data.sessionOrder || data.otherTools || typeof data.ramKnown === 'boolean') {
      actions.push({ type: 'sessionsDelta', delta: data });
    }
    if (data.graph) actions.push({ type: 'graphDelta', delta: data.graph });
  } else {
    return actions;
  }
  const rss = data.monitor && data.monitor.rssKB;
  if (typeof rss === 'number') actions.push({ type: 'monitorRss', value: rss });
  return actions;
}

// ---------------------------------------------------------------- derived

export const NEEDS_ATTENTION = (a) => a.kind !== 'main' && (a.status === 'failed' || a.status === 'quiet');

export function attentionList(graph) {
  if (!graph || !graph.agents) return [];
  // failed first, then quiet; stable by graph order inside each
  const failed = [], quiet = [];
  for (const a of graph.agents) {
    if (!NEEDS_ATTENTION(a)) continue;
    (a.status === 'failed' ? failed : quiet).push(a);
  }
  return failed.concat(quiet);
}

export function workflowOf(graph, agentId) {
  if (!graph || !graph.workflows) return null;
  const agent = (graph.agents || []).find((a) => a.id === agentId);
  if (!agent || !agent.workflowId) return null;
  return graph.workflows.find((w) => w.id === agent.workflowId) || null;
}

export function isExpanded(state, wf) {
  const v = state.expanded[wf.id];
  if (typeof v === 'boolean') return v;
  return (wf.total || (wf.agentIds || []).length) <= CLUSTER_THRESHOLD;
}

export function familyLabel(a) {
  return FAMILY_LABEL[a && a.family] || 'Unknown';
}

export function matchesSearch(agent, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return true;
  const fields = [agent.name, agent.model, familyLabel(agent), agent.status, agent.type];
  return fields.some((f) => typeof f === 'string' && f.toLowerCase().includes(q));
}

export function passesFilter(agent, filter) {
  if (filter === 'attention') return NEEDS_ATTENTION(agent);
  if (filter === 'working') return agent.status === 'working';
  return true;
}

// null = nothing dimmed; otherwise predicate(agent) false = dimmed (never hidden)
export function dimPredicate(state) {
  const q = state.search.trim();
  if (state.filter === 'all' && !q) return null;
  const filter = state.filter;
  return (agent) => passesFilter(agent, filter) && matchesSearch(agent, q);
}

export function searchMatches(graph, query, limit = 1000) {
  const q = String(query || '').trim();
  if (!graph || !q) return [];
  const out = [];
  for (const a of graph.agents || []) {
    if (matchesSearch(a, q)) { out.push(a); if (out.length >= limit) break; }
  }
  return out;
}

// ---------------------------------------------------------------- session titles (WP-11)
// A title can name a client, so presentation mode never shows one: the project
// name is used instead, and the main agent's name is swapped before the tree,
// map, detail or search read the graph.

export function sessionLabel(session, presentation) {
  if (!session) return '';
  const project = typeof session.project === 'string' ? session.project : '';
  if (presentation) return project;
  return (typeof session.title === 'string' && session.title) || project;
}

export function mainLabel(session, main, presentation) {
  const label = sessionLabel(session, presentation);
  if (label) return label;
  if (presentation) return 'main session';
  return (main && typeof main.name === 'string' && main.name) || 'main session';
}

// The graph as the page shows it: same object when nothing changes, else a
// shallow copy with only the main agent's name replaced.
export function viewGraph(graph, session, presentation) {
  if (!graph || !Array.isArray(graph.agents)) return graph;
  const i = graph.agents.findIndex((a) => a && a.kind === 'main');
  if (i < 0) return graph;
  const name = mainLabel(session, graph.agents[i], presentation);
  if (graph.agents[i].name === name) return graph;
  const agents = graph.agents.slice();
  agents[i] = { ...agents[i], name };
  return { ...graph, agents };
}

// Memoised view of the state: `graph` replaced by viewGraph(); the state object
// itself when the graph is unchanged, so `!==` checks on it keep working.
export function createViewer() {
  let last = { graph: undefined, title: undefined, project: undefined, presentation: undefined, out: undefined };
  return function view(state) {
    const session = (state.sessions || []).find((x) => x.id === state.selectedSession) || null;
    const title = session ? session.title : undefined;
    const project = session ? session.project : undefined;
    if (state.graph !== last.graph || title !== last.title || project !== last.project
      || state.presentation !== last.presentation) {
      last = { graph: state.graph, title, project, presentation: state.presentation,
        out: viewGraph(state.graph, session, state.presentation) };
    }
    return last.out === state.graph ? state : { ...state, graph: last.out };
  };
}

export function agentDuration(a, now) {
  if (!a || typeof a.startedAt !== 'number') return null;
  const end = typeof a.endedAt === 'number' ? a.endedAt : now;
  return Math.max(0, end - a.startedAt);
}

// Flattened rows for the virtualised tree. Row: {key, type, id, depth, ...}
// types: attn-head, agent, main, group, workflow, phase
export function flattenTree(state) {
  const g = state.graph;
  if (!g || !g.agents || !g.agents.length) return [];
  const rows = [];
  const byParent = new Map();
  const workflowAgents = new Set();
  for (const w of g.workflows || []) for (const id of w.agentIds || []) workflowAgents.add(id);
  for (const a of g.agents) {
    if (a.kind === 'main' || workflowAgents.has(a.id) || a.workflowId) continue;
    const p = a.parentId || 'main';
    if (!byParent.has(p)) byParent.set(p, []);
    byParent.get(p).push(a);
  }
  const attn = attentionList(g);
  if (attn.length) {
    rows.push({ key: 'h:attn', type: 'attn-head', count: attn.length, depth: 0 });
    for (const a of attn.slice(0, MAX_ATTENTION_ROWS)) rows.push({ key: 'att:' + a.id, type: 'agent', id: a.id, agent: a, depth: 1 });
  }
  const main = g.agents.find((a) => a.kind === 'main');
  if (main) rows.push({ key: 'a:main', type: 'main', id: main.id, agent: main, depth: 0 });

  // direct agents and their nested children (depth-first, cycle-safe)
  const direct = byParent.get('main') || [];
  const seen = new Set();
  let nonWfCount = 0;
  for (const list of byParent.values()) nonWfCount += list.length;
  if (nonWfCount) {
    rows.push({ key: 'h:direct', type: 'group', label: 'Direct agents', count: nonWfCount, depth: 0 });
    const walk = (a, depth) => {
      if (seen.has(a.id)) return;
      seen.add(a.id);
      rows.push({ key: 'a:' + a.id, type: 'agent', id: a.id, agent: a, depth });
      for (const c of byParent.get(a.id) || []) walk(c, Math.min(depth + 1, 6));
    };
    for (const a of direct) walk(a, 1);
    // nested agents whose parent is a workflow agent or unknown
    for (const [p, list] of byParent) {
      if (p === 'main') continue;
      for (const a of list) if (!seen.has(a.id)) walk(a, 1);
    }
  }

  const byId = new Map(g.agents.map((a) => [a.id, a]));
  (g.workflows || []).forEach((w, i) => {
    const open = isExpanded(state, w);
    const members = (w.agentIds || []).map((id) => byId.get(id)).filter(Boolean);
    let failed = 0, quiet = 0;
    for (const a of members) { if (a.status === 'failed') failed++; else if (a.status === 'quiet') quiet++; }
    rows.push({ key: 'w:' + w.id, type: 'workflow', id: w.id, workflow: w, ord: i + 1, open, failed, quiet, depth: 0 });
    if (!open) return;
    const phases = Array.isArray(w.phases) && w.phases.length ? w.phases.slice() : [];
    const groups = new Map(phases.map((p) => [p, []]));
    for (const a of members) {
      const p = a.phase || '';
      if (!groups.has(p)) groups.set(p, []);
      groups.get(p).push(a);
    }
    let k = 0;
    for (const [p, list] of groups) {
      k++;
      const done = list.filter((a) => a.status === 'done').length;
      rows.push({ key: 'p:' + w.id + ':' + k, type: 'phase', label: (p ? k + ' ' + p : 'No phase'), done, total: list.length, depth: 1, workflowId: w.id });
      for (const a of list) rows.push({ key: 'a:' + a.id, type: 'agent', id: a.id, agent: a, depth: 2 });
    }
  });
  return rows;
}

// Window of rows to render: [start, end) with overscan, for a fixed row height.
export function virtualWindow(scrollTop, viewport, rowHeight, total, overscan = 6) {
  if (total <= 0 || rowHeight <= 0) return { start: 0, end: 0 };
  const first = Math.floor(Math.max(0, scrollTop) / rowHeight);
  const count = Math.ceil(Math.max(0, viewport) / rowHeight);
  const start = Math.max(0, first - overscan);
  const end = Math.min(total, first + count + overscan);
  return { start, end: Math.max(start, end) };
}

// ---------------------------------------------------------------- sessions

export function isIdleHolding(s, now) {
  return !!(s.live && s.state === 'idle' && typeof s.idleSince === 'number'
    && now - s.idleSince > IDLE_FLAG_SECONDS && typeof s.rssKB === 'number' && s.rssKB > 0);
}

export function idleSummary(sessions, now) {
  let count = 0, kb = 0;
  for (const s of sessions) if (isIdleHolding(s, now)) { count++; kb += s.rssKB; }
  return { count, kb };
}

export function visibleSessions(state, now) {
  let list = state.sessions.slice();
  if (state.sessionFilter === 'idle') list = list.filter((s) => isIdleHolding(s, now));
  const recent = (s) => (typeof s.idleSince === 'number' ? s.idleSince : (s.startedAt || 0));
  const ram = (s) => (typeof s.rssKB === 'number' ? s.rssKB : -1);
  list.sort((a, b) => {
    if (!!a.live !== !!b.live) return a.live ? -1 : 1;  // ended sessions below live ones
    const d = state.sort === 'ram' ? ram(b) - ram(a) : recent(b) - recent(a);
    return d || String(a.id).localeCompare(String(b.id));
  });
  return list.slice(0, MAX_SESSION_CARDS);
}

// Launch link (WP-08, for the menu bar app): `/?t=<token>&session=<id>`. Returns the token, the
// wanted session (only a well-formed id, spec 4.3) and the address to put back without either.
const SESSION_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
export function readLaunchParams(href) {
  const url = new URL(href);
  const token = url.searchParams.get('t') || '';
  const raw = url.searchParams.get('session') || '';
  const had = url.searchParams.has('t') || url.searchParams.has('session');
  url.searchParams.delete('t');
  url.searchParams.delete('session');
  return { token, session: SESSION_ID_RE.test(raw) ? raw : '', had, clean: url.pathname + url.search + url.hash };
}

// First session to open: the one the link asked for, else this tab's last one, else the most
// recent live one; null when none applies.
export function chooseSession(state, { wanted = '', last = '' } = {}, now = Date.now() / 1000) {
  const list = state.sessions || [];
  for (const id of [wanted, last]) {
    const hit = id && list.find((x) => x.id === id);
    if (hit) return hit.id;
  }
  const live = visibleSessions({ ...state, sessionFilter: 'all', sort: 'recent' }, now).find((x) => x.live);
  return live ? live.id : null;
}

export function liveCount(sessions) {
  return sessions.filter((s) => s.live).length;
}

// ---------------------------------------------------------------- format

export function formatDuration(seconds) {
  if (typeof seconds !== 'number' || !isFinite(seconds) || seconds < 0) return '-';
  const s = Math.floor(seconds);
  if (s < 60) return s + 's';
  const m = Math.floor(s / 60);
  if (m < 60) return m + 'm';
  const h = Math.floor(m / 60);
  if (h < 24) return h + 'h ' + (m % 60) + 'm';
  return Math.floor(h / 24) + 'd ' + (h % 24) + 'h';
}

export function formatMB(kb) {
  if (typeof kb !== 'number' || !isFinite(kb)) return '-';
  const mb = kb / 1024;
  return (mb >= 10 ? Math.round(mb) : Math.round(mb * 10) / 10) + ' MB';
}

export function formatTokens(n) {
  if (typeof n !== 'number' || !isFinite(n)) return '-';
  if (n >= 1e6) return (Math.round(n / 1e5) / 10) + 'M';
  if (n >= 1e3) return (Math.round(n / 100) / 10) + 'k';
  return String(n);
}

export function truncate(text, n) {
  const s = String(text == null ? '' : text);
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
}

// ---------------------------------------------------------------- data source

export const SESSIONS_INTERVAL = 5000;
export const GRAPH_INTERVAL = 1000;
export const STOPPED_AFTER = 10000;

// env: {fetch, token, setTimeout, clearTimeout, now(), isVisible(), onVisibility(fn), EventSource?, useStream}
// Polls /api/sessions every 5 s and /api/graph every 1 s with If-None-Match,
// only while the page is visible; nothing is scheduled while hidden.
export function createSource(store, env) {
  const etags = { sessions: null, graph: null };
  const timers = { sessions: null, graph: null };
  let lastOk = env.now();
  let stream = null;
  let streamSession;
  let destroyed = false;

  const headers = (tag) => {
    const h = { 'X-Token': env.token };
    if (tag) h['If-None-Match'] = tag;
    return h;
  };
  const markOk = () => { lastOk = env.now(); store.dispatch({ type: 'stopped', value: false }); };
  const markFail = () => { if (env.now() - lastOk > STOPPED_AFTER) store.dispatch({ type: 'stopped', value: true }); };

  async function pollSessions() {
    try {
      const r = await env.fetch('/api/sessions', { headers: headers(etags.sessions), cache: 'no-store' });
      if (r.status === 200) {
        etags.sessions = r.headers.get('ETag');
        store.dispatch({ type: 'sessions', payload: await r.json() });
        markOk();
      } else if (r.status === 304) markOk();
      else markFail();
    } catch (e) { markFail(); }
    if (env.onTick) env.onTick('sessions');
  }

  async function pollGraph() {
    const id = store.state.selectedSession;
    if (!id) return;
    try {
      const r = await env.fetch('/api/graph?session=' + encodeURIComponent(id),
        { headers: headers(etags.graph), cache: 'no-store' });
      if (store.state.selectedSession !== id) return;
      if (r.status === 200) {
        etags.graph = r.headers.get('ETag');
        store.dispatch({ type: 'graph', graph: await r.json() });
        markOk();
      } else if (r.status === 304) markOk();
      else if (r.status === 404) markOk();  // session gone; keep the last graph
      else markFail();
    } catch (e) { markFail(); }
  }

  function schedule(name, fn, delay) {
    env.clearTimeout(timers[name]);
    timers[name] = null;
    if (destroyed || !env.isVisible() || stream) return;
    if (name === 'graph' && !store.state.selectedSession) return;  // nothing to watch
    timers[name] = env.setTimeout(async () => {
      timers[name] = null;
      await fn();
      schedule(name, fn, delay);
    }, delay);
  }

  function stopAll() {
    env.clearTimeout(timers.sessions); env.clearTimeout(timers.graph);
    timers.sessions = timers.graph = null;
    if (stream) { stream.close(); stream = null; }
  }

  // --- SSE (spec 4.6); one function so the switch is small ---
  function openStream() {
    const session = store.state.selectedSession;
    let url = '/api/stream?t=' + encodeURIComponent(env.token);
    if (session) url += '&session=' + encodeURIComponent(session);
    const es = new env.EventSource(url);
    streamSession = session;
    const handle = (type) => (ev) => {
      let data;
      try { data = JSON.parse(ev.data); } catch (e) { return; }
      for (const action of streamEventToActions(type, data)) store.dispatch(action);
      markOk();
    };
    es.addEventListener('snapshot', handle('snapshot'));
    es.addEventListener('delta', handle('delta'));
    es.onopen = markOk;
    es.onerror = () => {
      markFail();
      if (es.readyState === 2) {   // CLOSED: fall back to polling
        if (stream === es) stream = null;
        env.useStream = false;
        start();
      }
    };
    return es;
  }

  // The stopped banner while the stream is reconnecting needs one check timer.
  function start() {
    if (destroyed || !env.isVisible()) return;
    if (env.useStream && env.EventSource) {
      if (!stream || streamSession !== store.state.selectedSession) {
        if (stream) stream.close();
        stream = openStream();
      }
      return;
    }
    pollSessions().then(() => schedule('sessions', pollSessions, SESSIONS_INTERVAL));
    pollGraph().then(() => schedule('graph', pollGraph, GRAPH_INTERVAL));
  }

  const unVis = env.onVisibility(() => {
    if (env.isVisible()) { lastOk = env.now(); start(); } else stopAll();
  });

  const unSub = store.subscribe((state, prev) => {
    if (state.selectedSession !== prev.selectedSession) {
      etags.graph = null;
      if (stream || (env.useStream && env.EventSource)) start();
      else { env.clearTimeout(timers.graph); timers.graph = null; pollGraph().then(() => schedule('graph', pollGraph, GRAPH_INTERVAL)); }
    }
  });

  start();
  return {
    destroy() { destroyed = true; stopAll(); unVis(); unSub(); },
    get timers() { return { ...timers }; },
    get streaming() { return !!stream; },
  };
}

// ---------------------------------------------------------------- detail

// Normalises an /api/agent body to {task, steps: [{tool, text}], result,
// messages: [{dir, peer, summary}]} with the spec 4.5 length caps. Tolerant
// of missing fields. Body (WP-04): {task, steps: [{tool, text, at}], result,
// messages: {sent: [{to, count, summary}], received: [{from, ...}]}}. Returned to app.js
// only; never stored.
export function normaliseDetail(body) {
  const b = body && typeof body === 'object' ? body : {};
  const str = (v) => (typeof v === 'string' ? v : '');
  const task = str(b.task) || str(b.taskSummary) || str(b.description) || str(b.label);
  const stepsIn = Array.isArray(b.steps) ? b.steps : Array.isArray(b.lastSteps) ? b.lastSteps : [];
  const steps = stepsIn.slice(-5).map((s) => (typeof s === 'string'
    ? { tool: '', text: truncate(s, 200) }
    : { tool: str(s && (s.tool || s.name)), text: truncate(str(s && (s.text || s.summary)), 200) }));
  const result = truncate(str(b.result) || str(b.resultSummary), 600);
  const msgs = [];
  const add = (list, dir) => {
    if (!Array.isArray(list)) return;
    for (const m of list) {
      if (!m || typeof m !== 'object') continue;
      msgs.push({
        dir: m.dir || m.direction || dir || '',
        peer: str(m.peer || m.to || m.from),
        summary: truncate(str(m.summary), 120),
        count: typeof m.count === 'number' ? m.count : 1,
      });
    }
  };
  if (Array.isArray(b.messages)) add(b.messages, '');
  else if (b.messages && typeof b.messages === 'object') { add(b.messages.sent, 'sent'); add(b.messages.received, 'received'); }
  add(b.messagesSent, 'sent');
  add(b.messagesReceived, 'received');
  return { task: truncate(task, 600), steps, result, messages: msgs.slice(0, 50) };
}

// Empties the detail text nodes (spec 4.5: text not kept after deselection).
// Nodes need only `textContent` / `replaceChildren`, so tests pass plain objects.
export function blankDetail(nodes) {
  for (const n of nodes) {
    if (!n) continue;
    if (typeof n.replaceChildren === 'function') n.replaceChildren();
    n.textContent = '';
  }
}
