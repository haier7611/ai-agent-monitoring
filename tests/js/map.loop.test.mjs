// WP-06 / WP-08: render loop gating with a fake rAF, timers, visibility and IntersectionObserver;
// destroy() removes every listener and timer. Run: node --test 'tests/js/*.test.mjs'
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const load = (f) => vm.runInThisContext(readFileSync(new URL(f, import.meta.url), 'utf8'), { filename: f });
if (!globalThis.AgentMap) load('../../ai_agent_monitoring/static/map.js');
if (!globalThis.makeDemoGraph) load('map-demo-data.js');
const { AgentMap, makeDemoGraph } = globalThis;
const P = AgentMap.pure;

// A 2D context that accepts every call and property.
function fakeCtx() {
  const fn = () => proxy;
  const proxy = new Proxy(fn, {
    get: (t, k) => (k === 'measureText' ? () => ({ width: 10 }) : proxy),
    set: () => true,
    apply: () => proxy
  });
  return proxy;
}
class Target {
  constructor() { this.l = new Map(); }
  addEventListener(type, fn, o) {
    if (o && o.signal) o.signal.addEventListener('abort', () => this.removeEventListener(type, fn));
    if (!this.l.has(type)) this.l.set(type, new Set());
    this.l.get(type).add(fn);
  }
  removeEventListener(type, fn) { const s = this.l.get(type); if (s) s.delete(fn); }
  count() { let n = 0; this.l.forEach((s) => { n += s.size; }); return n; }
  fire(type, e = {}) { (this.l.get(type) || []).forEach((f) => f(e)); }
}
function fakeEnv() {
  const env = { rafs: new Map(), timers: new Map(), id: 0, t: 0, ios: [], ros: [] };
  const doc = new Target();
  doc.visibilityState = 'visible';
  doc.createElement = () => { const c = new Target(); c.style = {}; c.getContext = fakeCtx; c.setAttribute = () => {}; return c; };
  const parent = { children: [], insertBefore(c) { this.children.push(c); c.parentNode = this; }, removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; } };
  const canvas = new Target();
  Object.assign(canvas, { clientWidth: 800, clientHeight: 600, width: 0, height: 0, style: {}, tabIndex: -1, parentNode: parent,
    getContext: fakeCtx, setAttribute() {}, getAttribute() { return null; }, getBoundingClientRect: () => ({ left: 0, top: 0 }) });
  const win = new Target();
  win.devicePixelRatio = 2;
  let reduce = false;
  const mq = new Target();
  Object.defineProperty(mq, 'matches', { get: () => reduce });
  win.matchMedia = () => mq;
  class IO { constructor(cb) { this.cb = cb; this.on = true; env.ios.push(this); } observe() {} disconnect() { this.on = false; } }
  class RO { constructor(cb) { this.cb = cb; this.on = true; env.ros.push(this); } observe() {} disconnect() { this.on = false; } }
  env.opts = {
    window: win, document: doc, IntersectionObserver: IO, ResizeObserver: RO,
    raf: (f) => { const id = ++env.id; env.rafs.set(id, f); return id; },
    caf: (id) => env.rafs.delete(id),
    setTimeout: (f, ms) => { const id = ++env.id; env.timers.set(id, { f, ms }); return id; },
    clearTimeout: (id) => env.timers.delete(id),
    now: () => env.t
  };
  env.doc = doc; env.canvas = canvas; env.parent = parent; env.win = win; env.mq = mq;
  env.setReduce = (b) => { reduce = b; };
  // run every pending rAF / timer once (one "tick" of the event loop)
  env.flush = () => {
    const r = [...env.rafs.values()]; env.rafs.clear(); r.forEach((f) => f(env.t));
    const t = [...env.timers.values()]; env.timers.clear(); t.forEach((x) => { env.t += x.ms; x.f(); });
    const r2 = [...env.rafs.values()]; env.rafs.clear(); r2.forEach((f) => f(env.t));
  };
  env.pending = () => env.rafs.size + env.timers.size;
  return env;
}
function make(env, opts = {}) {
  return AgentMap.create(env.canvas, { env: env.opts, ...opts });
}

test('pure gating: animate only when working, visible, on screen and motion allowed', () => {
  const base = { working: true, visible: true, onScreen: true, reducedMotion: false };
  assert.equal(P.shouldAnimate(base), true);
  for (const k of ['working', 'visible', 'onScreen']) assert.equal(P.shouldAnimate({ ...base, [k]: false }), false, k);
  assert.equal(P.shouldAnimate({ ...base, reducedMotion: true }), false);
  assert.equal(P.frameInterval(base), 100);
  assert.equal(P.frameInterval({ ...base, working: false }), 0);
  assert.equal(P.frameInterval({ ...base, working: false, dragging: true }), 0, 'a drag redraws on change, no loop');
  assert.equal(P.frameInterval({ ...base, visible: false }), 0);
  assert.equal(P.frameInterval({ ...base, onScreen: false }), 0);
  assert.equal(P.frameInterval({ ...base, reducedMotion: true }), 0);
});

test('nothing working: one draw, then no frames scheduled', () => {
  const env = fakeEnv();
  const map = make(env);
  map.setGraph(makeDemoGraph({ allDone: true }));
  env.flush();
  assert.equal(env.pending(), 0);
  assert.ok(map._stats().framesLast10s >= 1);
  map.setGraph(makeDemoGraph({ allDone: true }));
  env.flush(); env.flush();
  assert.equal(env.pending(), 0);
  map.destroy();
});

test('something working and visible: 10 fps loop via timers', () => {
  const env = fakeEnv();
  const map = make(env);
  map.setGraph(makeDemoGraph());
  env.flush();
  assert.equal(env.timers.size, 1);
  assert.equal([...env.timers.values()][0].ms, 100);
  const before = map._stats().framesLast10s;
  env.flush(); env.flush();
  assert.ok(map._stats().framesLast10s > before);
  map.destroy();
  assert.equal(env.pending(), 0);
});

test('tab hidden: no frames scheduled, resumes when visible', () => {
  const env = fakeEnv();
  env.doc.visibilityState = 'hidden';
  const map = make(env);
  map.setGraph(makeDemoGraph());
  map.setSelection('main');
  assert.equal(env.pending(), 0);
  env.doc.visibilityState = 'visible';
  env.doc.fire('visibilitychange');
  assert.ok(env.pending() > 0);
  env.flush();
  env.doc.visibilityState = 'hidden';
  env.doc.fire('visibilitychange');
  env.flush(); // the in-flight wake-up may run once
  assert.equal(env.pending(), 0);
  map.destroy();
});

test('map off screen: no frames scheduled', () => {
  const env = fakeEnv();
  const map = make(env);
  map.setGraph(makeDemoGraph());
  env.ios[0].cb([{ isIntersecting: false }]);
  env.flush();
  assert.equal(env.pending(), 0);
  env.ios[0].cb([{ isIntersecting: true }]);
  env.flush();
  assert.equal(env.timers.size, 1);
  map.destroy();
});

test('reduced motion (toggle or OS setting): no loop', () => {
  const env = fakeEnv();
  const map = make(env);
  map.setGraph(makeDemoGraph());
  map.setReducedMotion(true);
  env.flush();
  assert.equal(env.pending(), 0);
  map.fit(); // a cut, never a flight
  env.flush();
  assert.equal(env.pending(), 0);
  map.destroy();

  const env2 = fakeEnv();
  env2.setReduce(true);
  const map2 = make(env2);
  map2.setGraph(makeDemoGraph());
  env2.flush();
  assert.equal(env2.pending(), 0);
  map2.destroy();
});

test('drag pans, wheel zooms around the pointer, keys pan and zoom; no loop afterwards', () => {
  const env = fakeEnv();
  const map = make(env);
  map.setGraph(makeDemoGraph({ allDone: true }));
  env.flush();
  assert.equal(map.toggleOrbit, undefined, 'no orbit');
  assert.equal(map.onOrbitChange, undefined);
  const c0 = map._camera();
  env.canvas.fire('pointerdown', { pointerId: 1, button: 0, clientX: 100, clientY: 100 });
  env.canvas.fire('pointermove', { pointerId: 1, clientX: 140, clientY: 70 });
  env.canvas.fire('pointerup', { pointerId: 1, clientX: 140, clientY: 70, type: 'pointerup' });
  const c1 = map._camera();
  assert.ok(Math.abs((c0.tx - c1.tx) * c1.zoom - 40) < 1e-6 && Math.abs((c0.ty - c1.ty) * c1.zoom + 30) < 1e-6, 'pans by the drag');
  assert.equal(c1.zoom, c0.zoom);
  env.flush();
  assert.equal(env.pending(), 0, 'drag ends: nothing scheduled');
  const under = P.unproject(600, 150, c1, 800, 600);
  env.canvas.fire('wheel', { deltaY: -100, clientX: 600, clientY: 150, preventDefault() {} });
  const c2 = map._camera();
  assert.ok(c2.zoom > c1.zoom);
  const still = P.unproject(600, 150, c2, 800, 600);
  assert.ok(Math.abs(still.x - under.x) < 1e-6 && Math.abs(still.y - under.y) < 1e-6, 'zoom around the pointer');
  env.canvas.fire('keydown', { key: 'ArrowLeft', preventDefault() {} });
  assert.ok(map._camera().tx < c2.tx, 'arrow pans');
  env.canvas.fire('keydown', { key: '+', preventDefault() {} });
  assert.ok(map._camera().zoom > c2.zoom);
  env.canvas.fire('keydown', { key: 'f', preventDefault() {} });
  assert.equal(map._camera().zoom, map._camera().baseZoom, 'F fits');
  env.flush();
  assert.equal(env.pending(), 0);
  map.destroy();
});

test('selecting an agent centres it at once (no animation)', () => {
  const env = fakeEnv();
  const map = make(env);
  const g = makeDemoGraph({ allDone: true });
  map.setGraph(g);
  env.flush();
  const id = g.agents.find((a) => a.kind === 'nested').id;
  map.setSelection(id);
  const st = P.layoutGraph(makeDemoGraph({ allDone: true }), P.newLayout());
  const p = P.project(st.pos.get(id), map._camera(), 800, 600);
  assert.equal(p.x, 400); assert.equal(p.y, 300);
  env.flush();
  assert.equal(env.pending(), 0, 'no flight frames');
  // a folded workflow agent expands its cluster and is centred too
  const wfa = g.agents.find((a) => a.workflowId === 'wf_r3p0aud1').id;
  map.setSelection(wfa);
  const q = P.project(st.pos.get(wfa), map._camera(), 800, 600);
  assert.equal(q.x, 400); assert.equal(q.y, 300);
  map.destroy();
});

test('destroy removes every listener, observer, timer and the overlay canvas', () => {
  const env = fakeEnv();
  const map = make(env);
  map.setGraph(makeDemoGraph());
  env.flush();
  assert.ok(env.canvas.count() > 0 && env.doc.count() > 0);
  assert.equal(env.parent.children.length, 1);
  map.destroy();
  assert.equal(env.canvas.count(), 0);
  assert.equal(env.doc.count(), 0);
  assert.equal(env.mq.count(), 0);
  assert.equal(env.pending(), 0);
  assert.ok(env.ios.every((o) => !o.on) && env.ros.every((o) => !o.on));
  assert.equal(env.parent.children.length, 0);
  map.setGraph(makeDemoGraph()); // calls after destroy are ignored
  assert.equal(env.pending(), 0);
});

test('interface: the WP-05 methods exist; click selects and calls onSelect', () => {
  const env = fakeEnv();
  const picked = [];
  const map = make(env, { onSelect: (id) => picked.push(id), onHover() {} });
  for (const m of ['setGraph', 'setSelection', 'setDim', 'setReducedMotion', 'setPresentation', 'fit', 'collapseAll', 'destroy']) {
    assert.equal(typeof map[m], 'function', m);
  }
  map.setGraph(makeDemoGraph());
  env.flush();
  // click the main star at its projected position
  const st = P.layoutGraph(makeDemoGraph(), P.newLayout());
  const cam = map._camera();
  const p = P.project(st.pos.get('main'), cam, 800, 600);
  env.canvas.fire('pointerdown', { pointerId: 1, clientX: p.x, clientY: p.y });
  env.canvas.fire('pointerup', { pointerId: 1, clientX: p.x, clientY: p.y, type: 'pointerup' });
  assert.deepEqual(picked, ['main']);
  env.canvas.fire('pointerdown', { pointerId: 1, clientX: 2, clientY: 2 });
  env.canvas.fire('pointerup', { pointerId: 1, clientX: 2, clientY: 2, type: 'pointerup' });
  assert.deepEqual(picked, ['main', null]);
  map.destroy();
});

test('devicePixelRatio is capped at 1.5', () => {
  const env = fakeEnv(); // window.devicePixelRatio = 2, canvas 800x600
  const map = make(env);
  assert.equal(env.canvas.width, 1200);
  assert.equal(env.canvas.height, 900);
  map.destroy();
});

test('only the primary button selects; a right-click does nothing', () => {
  const env = fakeEnv();
  const picked = [];
  const map = make(env, { onSelect: (id) => picked.push(id) });
  map.setGraph(makeDemoGraph());
  env.flush();
  const st = P.layoutGraph(makeDemoGraph(), P.newLayout());
  const p = P.project(st.pos.get('main'), map._camera(), 800, 600);
  env.canvas.fire('pointerdown', { pointerId: 1, button: 2, clientX: p.x, clientY: p.y });
  env.canvas.fire('pointerup', { pointerId: 1, button: 2, clientX: p.x, clientY: p.y, type: 'pointerup' });
  assert.deepEqual(picked, []);
  env.canvas.fire('pointerdown', { pointerId: 1, button: 0, clientX: p.x, clientY: p.y });
  env.canvas.fire('pointerup', { pointerId: 1, button: 0, clientX: p.x, clientY: p.y, type: 'pointerup' });
  assert.deepEqual(picked, ['main']);
  map.destroy();
});

test('first graph is fitted (also after an empty one); later updates never move the camera; a new session re-fits', () => {
  const env = fakeEnv();
  const map = make(env);
  map.setGraph({ session: null, live: false, agents: [], edges: [], workflows: [] });
  const g = makeDemoGraph();
  map.setGraph(g);
  const cam = map._camera();
  const st = P.layoutGraph(makeDemoGraph(), P.newLayout());
  const mainP = P.project(st.pos.get('main'), cam, 800, 600);
  assert.ok(mainP.x > 0 && mainP.x < 800, 'main on screen');
  map._camera({ tx: cam.tx + 40 }); // the user moved it
  const g2 = makeDemoGraph();
  g2.agents.push({ id: 'zz', parentId: 'main', kind: 'direct', name: 'late', status: 'working', family: 'haiku' });
  map.setGraph(g2);
  assert.equal(map._camera().tx, cam.tx + 40);
  assert.equal(map._camera().zoom, cam.zoom);
  assert.equal(map._camera().ty, cam.ty);
  map.setGraph(makeDemoGraph({ small: true, session: 'other-session' }));
  const c3 = map._camera();
  assert.notEqual(c3.tx, cam.tx + 40, 'new session fitted, not the moved view');
  assert.equal(c3.zoom, c3.baseZoom);
  map.destroy();
});

test('a family name from the prototype ("constructor") is drawn as unknown, frames keep running', () => {
  const env = fakeEnv();
  const map = make(env);
  const g = makeDemoGraph();
  g.agents[1].family = 'constructor';
  g.agents[2].family = '__proto__';
  map.setGraph(g);
  env.flush(); env.flush();
  assert.equal(env.timers.size, 1, 'loop still alive');
  map.destroy();
});

test('scheduler: one pending wake-up at most', () => {
  const env = fakeEnv();
  let n = 0;
  const s = P.createScheduler(env.opts, () => { n++; });
  s.request(); s.request(); s.request();
  assert.equal(env.rafs.size, 1);
  s.setInterval(100);
  env.flush();
  assert.ok(n >= 1 && env.pending() === 1);
  s.setInterval(0);
  env.flush();
  assert.equal(env.pending(), 0);
  s.stop();
});

test('fit uses the insets() option; a throwing insets() is ignored', () => {
  const cams = [null, () => ({ top: 0, right: 0, bottom: 250, left: 0 }), () => { throw new Error('x'); }].map((insets) => {
    const env = fakeEnv();
    const map = make(env, insets ? { insets } : {});
    map.setGraph(makeDemoGraph());
    const c = map._camera();
    map.destroy();
    return c;
  });
  assert.ok(cams[1].zoom < cams[0].zoom, 'less room: smaller zoom');
  assert.ok(cams[1].ty > cams[0].ty, 'content moved up, clear of the bottom overlay');
  assert.deepEqual(cams[2], cams[0], 'throwing insets() = no insets');
});

test('selecting an agent counts as moving the view: a resize no longer re-fits', () => {
  const env = fakeEnv();
  const map = make(env);
  const g = makeDemoGraph({ allDone: true });
  map.setGraph(g);
  const id = g.agents.find((a) => a.kind === 'nested').id;
  map.setSelection(id);
  const c = map._camera();
  env.canvas.clientWidth = 640; env.canvas.clientHeight = 480;
  env.ros[0].cb([]);
  const c2 = map._camera();
  assert.equal(c2.tx, c.tx); assert.equal(c2.ty, c.ty); assert.equal(c2.zoom, c.zoom);
  // without a selection, a resize does re-fit
  const env2 = fakeEnv();
  const map2 = make(env2);
  map2.setGraph(g);
  const d = map2._camera();
  env2.canvas.clientWidth = 640; env2.canvas.clientHeight = 480;
  env2.ros[0].cb([]);
  assert.notEqual(map2._camera().zoom, d.zoom);
  map.destroy(); map2.destroy();
});

