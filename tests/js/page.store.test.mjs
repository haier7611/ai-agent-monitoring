// WP-05 store reducers, deltas and the SSE adapter. Run: node --test tests/js/
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  initialState, reduce, createStore, applyGraphDelta, applySessionsDelta, streamEventToActions,
  normaliseDetail, readLaunchParams, chooseSession,
} from '../../ai_agent_monitoring/static/store.js';
import { agent, graph, session } from './page-helpers.mjs';

const withGraph = (g = graph('s1'), over = {}) => ({ ...initialState(), selectedSession: g.session, graph: g, ...over });

test('initial state takes saved presentation and reduced motion', () => {
  const s = initialState({ presentation: true, reducedMotion: true });
  assert.equal(s.presentation, true);
  assert.equal(s.reducedMotion, true);
  assert.equal(initialState().presentation, false);
});

test('sessions action stores the payload and tolerates junk', () => {
  let s = reduce(initialState(), { type: 'sessions', payload: { sessions: [session('a')], otherTools: [{ name: 'x' }], ramKnown: false } });
  assert.equal(s.sessions.length, 1);
  assert.equal(s.otherTools.length, 1);
  assert.equal(s.ramKnown, false);
  assert.equal(s.sessionsLoaded, true);
  s = reduce(s, { type: 'sessions', payload: { sessions: 'nope' } });
  assert.deepEqual(s.sessions, []);
  assert.equal(s.ramKnown, true);
});

test('selecting a session drops the old graph, selection and expansion', () => {
  const s = reduce(withGraph(graph('s1'), { selection: 'd0', expanded: { x: true } }), { type: 'selectSession', id: 's2' });
  assert.equal(s.selectedSession, 's2');
  assert.equal(s.graph, null);
  assert.equal(s.selection, null);
  assert.deepEqual(s.expanded, {});
  const same = withGraph();
  assert.equal(reduce(same, { type: 'selectSession', id: 's1' }), same);
});

test('a graph for another session is ignored', () => {
  const s = { ...initialState(), selectedSession: 's1' };
  assert.equal(reduce(s, { type: 'graph', graph: graph('s2') }), s);
  assert.equal(reduce(s, { type: 'graph', graph: graph('s1') }).graph.session, 's1');
});

test('select expands the workflow of a collapsed agent', () => {
  const g = graph('s1', { workflows: [['big', ['A', 'B'], 6]] });
  const s = reduce(withGraph(g), { type: 'select', id: 'wf_0-B-2' });
  assert.equal(s.selection, 'wf_0-B-2');
  assert.equal(s.expanded.wf_0, true);
  const cleared = reduce(s, { type: 'select', id: null });
  assert.equal(cleared.selection, null);
});

test('toggleWorkflow flips from the default (small open, big closed) and collapseAll closes all', () => {
  const g = graph('s1', { workflows: [['small', ['A'], 4], ['big', ['A', 'B'], 6]] });
  let s = withGraph(g);
  s = reduce(s, { type: 'toggleWorkflow', id: 'wf_0' });
  assert.equal(s.expanded.wf_0, false);
  s = reduce(s, { type: 'toggleWorkflow', id: 'wf_1' });
  assert.equal(s.expanded.wf_1, true);
  assert.equal(reduce(s, { type: 'toggleWorkflow', id: 'nope' }), s);
  s = reduce(s, { type: 'collapseAll' });
  assert.deepEqual(s.expanded, { wf_0: false, wf_1: false });
});

test('filter, search, sort and session filter are validated', () => {
  let s = initialState();
  assert.equal(reduce(s, { type: 'filter', value: 'evil' }).filter, 'all');
  assert.equal(reduce(s, { type: 'filter', value: 'attention' }).filter, 'attention');
  assert.equal(reduce(s, { type: 'search', value: 'x'.repeat(500) }).search.length, 100);
  assert.equal(reduce(s, { type: 'sort', value: 'ram' }).sort, 'ram');
  assert.equal(reduce(s, { type: 'sort', value: 'x' }).sort, 'recent');
  assert.equal(reduce(s, { type: 'sessionFilter', value: 'idle' }).sessionFilter, 'idle');
  s = reduce(s, { type: 'monitorRss', value: 'big' });
  assert.equal(s.monitorRssKB, null);
});

test('store notifies only on real changes', () => {
  const store = createStore();
  let calls = 0;
  store.subscribe(() => { calls++; });
  store.dispatch({ type: 'stopped', value: false });
  store.dispatch({ type: 'unknown' });
  assert.equal(calls, 0);
  store.dispatch({ type: 'presentation', value: true });
  assert.equal(calls, 1);
});

test('graph delta merges changed items, removes ids and edge objects, keeps order', () => {
  const g = graph('s1', { direct: 3 });
  const next = applyGraphDelta(g, {
    session: 's1', live: false,
    agents: { changed: [agent('d1', { status: 'failed' }), agent('d9')], removed: ['d0'] },
    edges: { removed: [{ from: 'main', to: 'd0', kind: 'started' }] },
  });
  assert.deepEqual(next.agents.map((a) => a.id), ['main', 'd1', 'd2', 'd9']);
  assert.equal(next.agents[1].status, 'failed');
  assert.equal(next.edges.some((e) => e.to === 'd0'), false);
  assert.equal(next.live, false);
  assert.equal(g.agents.length, 4, 'input not mutated');
});

test('graph delta for another session is ignored by the reducer', () => {
  const s = withGraph(graph('s1'));
  assert.equal(reduce(s, { type: 'graphDelta', delta: { session: 's2', agents: { removed: ['d0'] } } }), s);
});

test('sessions delta applies changed/removed and the server order', () => {
  const state = { sessions: [session('a'), session('b'), session('c')] };
  const out = applySessionsDelta(state, { sessions: { changed: [session('b', { state: 'idle' })], removed: ['a'] }, sessionOrder: ['c', 'b'], ramKnown: false });
  assert.deepEqual(out.sessions.map((s) => s.id), ['c', 'b']);
  assert.equal(out.sessions[1].state, 'idle');
  assert.equal(out.ramKnown, false);
});

test('SSE adapter: snapshot gives sessions, graph and monitor RSS', () => {
  const acts = streamEventToActions('snapshot', { sessions: [session('a')], otherTools: [], ramKnown: true, graph: graph('a'), monitor: { rssKB: 11000 } });
  assert.deepEqual(acts.map((a) => a.type), ['sessions', 'graph', 'monitorRss']);
  assert.equal(acts[2].value, 11000);
  const noGraph = streamEventToActions('snapshot', { sessions: [], otherTools: [], ramKnown: true, graph: null, monitor: { rssKB: null } });
  assert.deepEqual(noGraph.map((a) => a.type), ['sessions']);
});

test('SSE adapter: delta splits sessions and graph parts; junk is ignored', () => {
  const acts = streamEventToActions('delta', { sessions: { changed: [session('a')] }, graph: { session: 'a', agents: { removed: ['x'] } } });
  assert.deepEqual(acts.map((a) => a.type), ['sessionsDelta', 'graphDelta']);
  assert.deepEqual(streamEventToActions('delta', { monitor: { rssKB: 5 } }).map((a) => a.type), ['monitorRss']);
  assert.deepEqual(streamEventToActions('delta', null), []);
  assert.deepEqual(streamEventToActions('other', { sessions: [] }), []);
  const store = createStore();
  store.dispatch({ type: 'selectSession', id: 'a' });
  for (const a of streamEventToActions('snapshot', { sessions: [session('a')], otherTools: [], ramKnown: true, graph: graph('a') })) store.dispatch(a);
  for (const a of streamEventToActions('delta', { graph: { session: 'a', agents: { changed: [agent('new')] } } })) store.dispatch(a);
  assert.ok(store.state.graph.agents.some((a) => a.id === 'new'));
});

test('detail normaliser caps lengths and reads the WP-04 shape', () => {
  const d = normaliseDetail({
    task: 't'.repeat(900),
    steps: Array.from({ length: 8 }, (_, i) => ({ tool: 'Bash', text: 'x'.repeat(300), at: i })),
    result: 'r'.repeat(900),
    messages: { sent: [{ to: 'main', count: 2, summary: 's'.repeat(200) }], received: [{ from: 'a1', count: 1, summary: 'hi' }] },
  });
  assert.equal(d.task.length, 600);
  assert.equal(d.steps.length, 5);
  assert.equal(d.steps[0].text.length, 200);
  assert.equal(d.result.length, 600);
  assert.deepEqual(d.messages.map((m) => [m.dir, m.peer, m.count]), [['sent', 'main', 2], ['received', 'a1', 1]]);
  assert.equal(d.messages[0].summary.length, 120);
  const empty = normaliseDetail(null);
  assert.deepEqual(empty, { task: '', steps: [], result: '', messages: [] });
});

test('launch link: ?t= and ?session= are read, then both stripped from the address', () => {
  const p = readLaunchParams('http://127.0.0.1:7311/?t=abc123&session=sess-1_A&x=1#h');
  assert.equal(p.token, 'abc123');
  assert.equal(p.session, 'sess-1_A');
  assert.equal(p.had, true);
  assert.equal(p.clean, '/?x=1#h');
  const q = readLaunchParams('http://127.0.0.1:7311/?session=../etc');
  assert.equal(q.session, '', 'malformed id ignored');
  assert.equal(q.clean, '/', 'still stripped');
  assert.equal(readLaunchParams('http://127.0.0.1:7311/?session=' + 'a'.repeat(65)).session, '');
  const none = readLaunchParams('http://127.0.0.1:7311/');
  assert.deepEqual({ ...none }, { token: '', session: '', had: false, clean: '/' });
});

test('chooseSession: the linked session if listed, else the last one, else the most recent live one', () => {
  const s = { ...initialState(), sessions: [
    session('old', { live: false, state: 'ended', idleSince: 100 }),
    session('live1', { idleSince: 2000 }), session('live2', { idleSince: 3000 }), session('last') ] };
  assert.equal(chooseSession(s, { wanted: 'old', last: 'last' }, 4000), 'old');
  assert.equal(chooseSession(s, { wanted: 'gone', last: 'last' }, 4000), 'last', 'unknown id falls back');
  assert.equal(chooseSession(s, { wanted: 'gone', last: 'gone2' }, 4000), chooseSession(s, {}, 4000));
  assert.ok(['live1', 'live2', 'last'].includes(chooseSession(s, {}, 4000)));
  assert.equal(chooseSession({ ...initialState(), sessions: [session('e', { live: false, state: 'ended' })] }, { wanted: 'x' }, 4000), null);
});

test('app.js strips the launch parameters with replaceState and uses chooseSession', async () => {
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('../../ai_agent_monitoring/static/app.js', import.meta.url), 'utf8');
  assert.match(src, /history\.replaceState\(null, '', p\.clean\)/);
  assert.match(src, /chooseSession\(s, \{ wanted: launch\.session/);
});

