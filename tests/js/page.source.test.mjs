// WP-05 data source: ETag polling only while visible, SSE with fallback, stopped banner.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createStore, createSource, SESSIONS_INTERVAL, GRAPH_INTERVAL } from '../../ai_agent_monitoring/static/store.js';
import { graph, session } from './page-helpers.mjs';

function fakeEnv({ visible = true, responder, EventSource } = {}) {
  const timers = new Map();
  let next = 1;
  let clock = 0;
  const visFns = [];
  const calls = [];
  const env = {
    token: 'tok',
    visible,
    calls,
    timers,
    fetch: async (url, opts) => {
      calls.push({ url, headers: opts.headers });
      return responder(url, opts);
    },
    setTimeout: (fn, ms) => { const id = next++; timers.set(id, { fn, at: clock + ms }); return id; },
    clearTimeout: (id) => { timers.delete(id); },
    now: () => clock,
    isVisible: () => env.visible,
    onVisibility: (fn) => { visFns.push(fn); return () => {}; },
    setVisible(v) { env.visible = v; visFns.forEach((f) => f()); },
    async advance(ms) {
      clock += ms;
      for (;;) {
        const due = [...timers.entries()].filter(([, t]) => t.at <= clock).sort((a, b) => a[1].at - b[1].at);
        if (!due.length) break;
        const [id, t] = due[0];
        timers.delete(id);
        await t.fn();
      }
      await flush();
    },
    EventSource,
    useStream: !!EventSource,
  };
  return env;
}

const flush = () => new Promise((r) => setImmediate(r));

function resp(status, body, etag) {
  return { status, ok: status === 200, headers: { get: (k) => (k === 'ETag' ? etag || null : null) }, json: async () => body };
}

test('polls sessions with the token and If-None-Match; a 304 dispatches nothing', async () => {
  let n = 0;
  const env = fakeEnv({ responder: (url, opts) => {
    if (url === '/api/sessions') {
      n++;
      if (opts.headers['If-None-Match'] === '"e1"') return resp(304);
      return resp(200, { sessions: [session('a')], otherTools: [], ramKnown: true }, '"e1"');
    }
    return resp(404);
  } });
  const store = createStore();
  let changes = 0;
  store.subscribe(() => { changes++; });
  const src = createSource(store, env);
  await flush(); await flush();
  assert.equal(store.state.sessions.length, 1);
  assert.equal(env.calls[0].headers['X-Token'], 'tok');
  const before = changes;
  await env.advance(SESSIONS_INTERVAL);
  assert.equal(n, 2);
  assert.equal(env.calls.at(-1).headers['If-None-Match'], '"e1"');
  assert.equal(changes, before);
  src.destroy();
  assert.equal(env.timers.size, 0);
});

test('no graph timer without a session; graph polled every second once one is picked', async () => {
  const env = fakeEnv({ responder: (url) => {
    if (url.startsWith('/api/graph')) return resp(200, graph('s1'), '"g"');
    return resp(200, { sessions: [session('s1')], otherTools: [], ramKnown: true }, '"s"');
  } });
  const store = createStore();
  const src = createSource(store, env);
  await flush(); await flush();
  assert.equal(src.timers.graph, null);
  store.dispatch({ type: 'selectSession', id: 's1' });
  await flush(); await flush();
  assert.equal(store.state.graph.session, 's1');
  assert.ok(src.timers.graph);
  const graphCalls = () => env.calls.filter((c) => c.url.startsWith('/api/graph')).length;
  const before = graphCalls();
  await env.advance(GRAPH_INTERVAL);
  assert.equal(graphCalls(), before + 1);
  assert.equal(env.calls.at(-1).url, '/api/graph?session=s1');
  src.destroy();
});

test('nothing is scheduled or fetched while the tab is hidden; resumes when visible', async () => {
  const env = fakeEnv({ visible: false, responder: () => resp(200, { sessions: [], otherTools: [], ramKnown: true }, '"s"') });
  const store = createStore();
  const src = createSource(store, env);
  await flush();
  assert.equal(env.calls.length, 0);
  assert.equal(env.timers.size, 0);
  env.setVisible(true);
  await flush(); await flush();
  assert.equal(env.calls.length, 1);
  assert.ok(env.timers.size > 0);
  env.setVisible(false);
  assert.equal(env.timers.size, 0);
  await env.advance(60000);
  assert.equal(env.calls.length, 1);
  src.destroy();
});

test('stopped banner after failures for over 10 s, cleared on the next success', async () => {
  let up = false;
  const env = fakeEnv({ responder: () => {
    if (!up) throw new Error('down');
    return resp(200, { sessions: [], otherTools: [], ramKnown: true }, '"s"');
  } });
  const store = createStore();
  const src = createSource(store, env);
  await flush();
  assert.equal(store.state.stopped, false);
  await env.advance(SESSIONS_INTERVAL);
  await env.advance(SESSIONS_INTERVAL);
  assert.equal(store.state.stopped, false);
  await env.advance(SESSIONS_INTERVAL);
  assert.equal(store.state.stopped, true);
  up = true;
  await env.advance(SESSIONS_INTERVAL);
  assert.equal(store.state.stopped, false);
  src.destroy();
});

class FakeES {
  static all = [];
  constructor(url) { this.url = url; this.readyState = 0; this.handlers = {}; this.closed = false; FakeES.all.push(this); }
  addEventListener(type, fn) { this.handlers[type] = fn; }
  emit(type, data) { this.handlers[type]({ data: JSON.stringify(data) }); }
  close() { this.closed = true; this.readyState = 2; }
}

test('SSE: stream used instead of polling, token in ?t=, reopened per session, falls back on close', async () => {
  FakeES.all = [];
  const env = fakeEnv({ EventSource: FakeES, responder: () => resp(200, { sessions: [], otherTools: [], ramKnown: true }, '"s"') });
  const store = createStore();
  const src = createSource(store, env);
  assert.equal(env.calls.length, 0, 'no polling while streaming');
  assert.equal(FakeES.all[0].url, '/api/stream?t=tok');
  FakeES.all[0].emit('snapshot', { sessions: [session('s1')], otherTools: [], ramKnown: true, graph: null, monitor: { rssKB: 9000 } });
  assert.equal(store.state.sessions.length, 1);
  assert.equal(store.state.monitorRssKB, 9000);
  store.dispatch({ type: 'selectSession', id: 's1' });
  assert.equal(FakeES.all[0].closed, true);
  const es = FakeES.all[1];
  assert.equal(es.url, '/api/stream?t=tok&session=s1');
  es.emit('snapshot', { sessions: [session('s1')], otherTools: [], ramKnown: true, graph: graph('s1') });
  es.emit('delta', { graph: { session: 's1', agents: { removed: ['d0'] } } });
  assert.equal(store.state.graph.agents.some((a) => a.id === 'd0'), false);
  es.readyState = 2;
  es.onerror();
  await flush(); await flush();
  assert.ok(env.calls.some((c) => c.url === '/api/sessions'), 'fell back to polling');
  assert.equal(src.streaming, false);
  src.destroy();
  assert.equal(env.timers.size, 0);
});

test('a poll in flight when the tab goes hidden does not re-arm a timer', async () => {
  let release;
  const env = fakeEnv({ responder: () => new Promise((r) => { release = () => r(resp(200, { sessions: [], otherTools: [], ramKnown: true }, '"s"')); }) });
  const store = createStore();
  const src = createSource(store, env);
  release();                       // first poll completes while visible
  await flush(); await flush();
  assert.ok(src.timers.sessions, 'timer armed while visible');
  env.clock = 0;
  const pending = env.advance(SESSIONS_INTERVAL);   // second poll starts, fetch pending
  await flush();
  env.setVisible(false);           // hidden mid-fetch
  release();
  await pending;
  await flush();
  assert.equal(env.timers.size, 0, 'no timer pending while hidden');
  assert.equal(src.timers.sessions, null);
  src.destroy();
});
