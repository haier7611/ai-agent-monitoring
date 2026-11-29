// WP-06 / WP-08: clusters, label budget and edge rules (pure functions). Run: node --test 'tests/js/*.test.mjs'
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const load = (f) => vm.runInThisContext(readFileSync(new URL(f, import.meta.url), 'utf8'), { filename: f });
if (!globalThis.AgentMap) load('../../ai_agent_monitoring/static/map.js');
if (!globalThis.makeDemoGraph) load('map-demo-data.js');
const P = globalThis.AgentMap.pure;
const makeDemoGraph = globalThis.makeDemoGraph;

function scene(g, view = {}) {
  const st = P.layoutGraph(g, P.newLayout());
  return { st, sc: P.buildScene(g, st, view) };
}
const star = (id, status, extra = {}) => ({ item: { id, type: 'star', status, main: id === 'main', dim: 1, match: false, agent: { id, name: id, family: 'opus' }, ...extra }, x: 0, y: 0, z: 0 });

// ---- clusters
test('workflows over 8 agents start as clusters; 8 or fewer are always open', () => {
  const g = makeDemoGraph();
  const { sc } = scene(g);
  assert.deepEqual([...sc.clusters.keys()].sort(), ['wf_c0nf1g7a', 'wf_r3p0aud1']);
  const ids = new Set(sc.items.map((i) => i.id));
  assert.ok(ids.has('wf:wf_c0nf1g7a'));
  assert.ok(!ids.has('c0nf1g-0-0e4'), 'agents in a collapsed cluster are folded');
  assert.ok(ids.has('d0cswp-0-0e4'), 'small workflow stays open');
  assert.ok(sc.items.every((i) => i.dim === 1), 'nothing dimmed while nothing is expanded');
});

test('cluster summary: label, worst status (failed beats quiet), phase states', () => {
  const g = makeDemoGraph();
  const byId = new Map(g.agents.map((a) => [a.id, a]));
  const s = P.clusterSummary(g.workflows[0], byId, 1);
  assert.equal(s.label, 'wf 1: config-review 41/60');
  assert.equal(s.worst, '✕1');
  assert.deepEqual(s.phaseStates, ['done', 'running', 'running', 'future']);
  assert.equal(s.attention, true);
  // quiet only
  const wf = { id: 'w', name: 'n', phases: ['A'], agentIds: ['q', 'd'], done: 1, total: 2 };
  const m = new Map([['q', { id: 'q', status: 'quiet', phase: 'A' }], ['d', { id: 'd', status: 'done', phase: 'A' }]]);
  assert.equal(P.clusterSummary(wf, m, 3).worst, '!1');
  assert.equal(P.clusterSummary(wf, m, 3).label, 'wf 3: n 1/2');
});

test('expanding a cluster dims the others to 30%', () => {
  const g = makeDemoGraph();
  const { sc } = scene(g, { expanded: ['wf_c0nf1g7a'] });
  const by = new Map(sc.items.map((i) => [i.id, i]));
  assert.equal(by.get('c0nf1g-0-0e4').dim, 1);
  assert.equal(by.get('main').dim, 1);
  assert.equal(by.get('wf:wf_r3p0aud1').dim, 0.3);
  assert.equal(by.get(g.agents[1].id).dim, 0.3);
});

test('at most 2 open; a third closes the oldest unless it needs attention', () => {
  const none = () => false;
  assert.deepEqual(P.expandList(['a', 'b'], 'c', none), ['b', 'c']);
  assert.deepEqual(P.expandList(['a', 'b'], 'c', (id) => id === 'a'), ['a', 'c']);
  assert.deepEqual(P.expandList(['a', 'b'], 'c', (id) => id !== 'c'), ['a', 'b', 'c']);
  assert.deepEqual(P.expandList(['a', 'b'], 'a', none), ['b', 'a']);
});

test('dim predicate dims non-matching stars to 15% and marks matches', () => {
  const g = makeDemoGraph();
  const { sc } = scene(g, { dim: (a) => a.status === 'failed' });
  const by = new Map(sc.items.map((i) => [i.id, i]));
  const failed = g.agents.find((a) => a.kind === 'direct' && a.status === 'failed');
  assert.equal(by.get(failed.id).dim, 1);
  assert.equal(by.get(failed.id).match, true);
  assert.equal(by.get('main').dim, 0.15);
  assert.equal(by.get('wf:wf_c0nf1g7a').dim, 1, 'cluster with a matching member stays bright');
  assert.equal(by.get('wf:wf_r3p0aud1').dim, 0.15);
  // a throwing predicate never hides anything
  const { sc: sc2 } = scene(g, { dim: () => { throw new Error('x'); } });
  assert.ok(sc2.items.every((i) => i.dim === 1));
});

// ---- labels
test('label budget: at most 12, in priority order', () => {
  const c = [];
  for (let i = 0; i < 30; i++) c.push({ ...star('w' + i, 'working'), y: i * 40 });
  c.push({ ...star('f1', 'failed'), y: 2000 });
  c.push({ ...star('q1', 'quiet'), y: 2100 });
  c.push({ ...star('main', 'working'), y: 2200 });
  c.push({ ...star('s1', 'waiting'), y: 2300 });
  const got = P.selectLabels(c, { selection: 's1', zoomFactor: 1 });
  assert.equal(got.length, 12);
  assert.deepEqual(got.slice(0, 4), ['s1', 'f1', 'q1', 'main'], 'selected is placed first, then priority order');
});

test('label priority order: failed > quiet > selected > match > main > working > waiting > cluster > done', () => {
  const pri = (s, extra) => P.labelPriority(star(extra && extra.id || 'x', s, extra).item, 'sel');
  const order = [pri('failed'), pri('quiet'), pri('done', { id: 'sel' }), pri('done', { match: true }),
    pri('idle', { id: 'main', main: true }), pri('working'), pri('waiting'),
    P.labelPriority({ type: 'cluster', id: 'wf:w', summary: { counts: { failed: 0, quiet: 0, working: 0 } } }, null), pri('done')];
  for (let i = 1; i < order.length; i++) assert.ok(order[i] > order[i - 1], 'step ' + i);
  // a cluster ranks by its worst member
  assert.equal(P.labelPriority({ type: 'cluster', id: 'wf:w', summary: { counts: { failed: 2, quiet: 0, working: 0 } } }, null), P.PRI.failed);
});

test('cluster labels: outside the 12 budget, at most 6, skipped only under a higher-priority label', () => {
  const cl = (id, y) => ({ item: { id, type: 'cluster', dim: 1, match: false, summary: { counts: { failed: 0, quiet: 0, working: 0 }, label: 'wf 1: ' + id + ' 0/9', worst: '' } }, x: 0, y, z: 0 });
  const c = [];
  for (let i = 0; i < 30; i++) c.push({ ...star('w' + i, 'working'), y: i * 40 });
  for (let i = 0; i < 8; i++) c.push(cl('wf:c' + i, 2000 + i * 40));
  const got = P.selectLabels(c, { selection: null, zoomFactor: 1 });
  assert.equal(got.filter((id) => !id.startsWith('wf:')).length, 12);
  assert.equal(got.filter((id) => id.startsWith('wf:')).length, 6);
  // a cluster label under a failed star's label is skipped; over a done star's it wins
  assert.deepEqual(P.selectLabels([star('f1', 'failed'), cl('wf:x', 0)], { selection: null }), ['f1']);
  assert.deepEqual(P.selectLabels([{ ...star('d1', 'done'), x: 0 }, cl('wf:x', 0)], { selection: null, zoomFactor: 2 }), ['wf:x']);
});

test('done labels only when zoomed >= 1.6x or selected', () => {
  const c = [{ ...star('d1', 'done'), y: 0 }, { ...star('d2', 'done'), y: 100 }, { ...star('a1', 'abandoned'), y: 200 }];
  assert.deepEqual(P.selectLabels(c, { selection: null, zoomFactor: 1.5 }), []);
  assert.deepEqual(P.selectLabels(c, { selection: 'd2', zoomFactor: 1 }), ['d2']);
  assert.equal(P.selectLabels(c, { selection: null, zoomFactor: 1.6 }).length, 3);
});

test('overlapping labels: the lower priority one is dropped', () => {
  const c = [star('f1', 'failed'), star('w1', 'working')];
  assert.deepEqual(P.selectLabels(c, { selection: null, zoomFactor: 1 }), ['f1']);
});

test('dense group: overlapping labels never stack, one summary label "10 quiet"', () => {
  const c = [];
  for (let i = 0; i < 10; i++) c.push({ ...star('q' + i, 'quiet', { agent: { id: 'q' + i, name: 'Report ' + i, family: 'fable' } }), x: 300 + i * 0.7, y: 200 + (i % 3) });
  const got = P.selectLabels(c, { selection: null, zoomFactor: 1 });
  assert.deepEqual(got, ['q0']);
  assert.deepEqual({ ...got.groups.q0 }, { hidden: 9, status: 'quiet' });
  const t = P.groupLabelText(c[0].item, got.groups.q0);
  assert.equal(t.name, '10 quiet');
  assert.equal(t.sub, 'Report 0 and 9 more');
  // same-priority labels side by side: no overlap check passes them both
  const apart = [{ ...star('a', 'quiet'), x: 0, y: 0 }, { ...star('b', 'quiet'), x: 0, y: 60 }];
  assert.deepEqual(P.selectLabels(apart, { selection: null }), ['a', 'b']);
  // mixed statuses or only 2 stars: no summary, the head keeps its own label; a selected star wins the spot
  const mixed = [{ ...star('f', 'failed'), x: 0, y: 0 }, { ...star('q', 'quiet'), x: 1, y: 1 }, { ...star('s', 'working'), x: 2, y: 0 }];
  const m = P.selectLabels(mixed, { selection: 's' });
  assert.deepEqual(m, ['s']);
  assert.equal(m.groups.s, undefined);
  const pair = P.selectLabels([{ ...star('a', 'quiet'), x: 0, y: 0 }, { ...star('b', 'quiet'), x: 1, y: 0 }], { selection: null });
  assert.deepEqual(pair, ['a']);
  assert.equal(pair.groups.a, undefined);
});

test('names are cut at 22 characters; status words in the label', () => {
  assert.equal(P.cutName('abcdefghijklmnopqrstuvwxyz'), 'abcdefghijklmnopqrstu…');
  assert.equal(P.cutName('abcdefghijklmnopqrstuv'), 'abcdefghijklmnopqrstuv');
  assert.equal(P.labelText(star('a', 'abandoned').item).sub, 'abandoned');
  assert.equal(P.labelText(star('main', 'idle').item).sub, 'idle');
  assert.equal(P.labelText(star('a', 'failed').item).sub, '✕ failed');
});

// ---- edges
test('started: one line per started agent, none to waiting, one per workflow', () => {
  const g = makeDemoGraph();
  const { st, sc } = scene(g);
  const e = P.selectEdges(g, sc, st, { selection: null });
  const nonWf = g.agents.filter((a) => a.parentId && !a.workflowId && a.status !== 'waiting').length;
  assert.equal(e.started.length, nonWf + 3);
  assert.equal(e.message.length, 0, 'no message lines without a selection');
});

test('handover: one dotted line per phase pair, only for open workflows', () => {
  const g = makeDemoGraph();
  let { st, sc } = scene(g);
  assert.equal(P.selectEdges(g, sc, st, {}).handover.length, 2, 'only the small open workflow');
  sc = P.buildScene(g, st, { expanded: ['wf_c0nf1g7a'] });
  assert.equal(P.selectEdges(g, sc, st, {}).handover.length, 5);
});

test('messages only for the selected star; to a collapsed cluster one line "×n"', () => {
  const g = makeDemoGraph();
  const { st, sc } = scene(g);
  const sel = g.agents.filter((a) => a.kind === 'direct')[147].id;
  const e = P.selectEdges(g, sc, st, { selection: sel });
  assert.equal(e.message.length, 2);
  assert.ok(e.message.some((m) => m.label.indexOf('add the MX records') >= 0 && m.label.indexOf('×2') > 0));
  const m = P.selectEdges(g, sc, st, { selection: 'main' });
  const cl = m.message.filter((x) => x.label === '×3');
  assert.equal(cl.length, 1, 'collapsed cluster gets one "×3" line');
  const pres = P.selectEdges(g, sc, st, { selection: sel, presentation: true });
  assert.ok(pres.message.every((x) => x.label.indexOf('MX') < 0), 'presentation hides summaries');
  const sc2 = P.buildScene(g, st, { expanded: ['wf_c0nf1g7a'] });
  const open = P.selectEdges(g, sc2, st, { selection: 'main' });
  assert.ok(open.message.some((x) => x.label.indexOf('re-check finding 12') >= 0), 'open workflow shows the summary');
});

test('flat map: no 3D, orbit, twinkle or flight code left', () => {
  const src = readFileSync(new URL('../../ai_agent_monitoring/static/map.js', import.meta.url), 'utf8');
  for (const w of ['yaw', 'pitch', 'orbit', 'Orbit', 'twinkle', 'flyTo', 'FOCAL', 'sprite', 'rays(']) assert.ok(!src.includes(w), w);
});
