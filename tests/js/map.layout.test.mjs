// WP-06: layout (append-only), projection and fit. Run: node --test tests/js/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const load = (f) => vm.runInThisContext(readFileSync(new URL(f, import.meta.url), 'utf8'), { filename: f });
if (!globalThis.AgentMap) load('../../ai_agent_monitoring/static/map.js');
if (!globalThis.makeDemoGraph) load('map-demo-data.js');
const P = globalThis.AgentMap.pure;
const makeDemoGraph = globalThis.makeDemoGraph;

const snapshot = (st) => JSON.stringify([...st.pos.entries()]);

test('layout is deterministic', () => {
  const g = makeDemoGraph();
  assert.equal(snapshot(P.layoutGraph(g, P.newLayout())), snapshot(P.layoutGraph(makeDemoGraph(), P.newLayout())));
  assert.equal(P.layoutGraph(g, P.newLayout()).pos.size, g.agents.length);
});

test('adding agents never moves existing ones', () => {
  const small = makeDemoGraph({ small: true, direct: 40, nested: 5 });
  const st = P.layoutGraph(small, P.newLayout());
  const before = new Map([...st.pos].map(([k, v]) => [k, { ...v }]));
  // grow: more direct, nested and workflow agents, a new workflow, a new phase name
  const big = makeDemoGraph({ direct: 150, nested: 30 });
  big.agents.push({ id: 'late-1', parentId: 'main', kind: 'workflow', name: 'x', status: 'working', phase: 'Unknown phase', workflowId: 'wf_c0nf1g7a', family: 'opus' });
  big.workflows[0].agentIds.push('late-1');
  P.layoutGraph(big, st);
  for (const [id, p] of before) assert.deepEqual({ ...st.pos.get(id) }, p, 'moved: ' + id);
  assert.ok(st.pos.has('late-1'));
  assert.equal(st.pos.size, big.agents.length);
});

test('main is at the left, direct agents next, workflows to the right as phase columns', () => {
  const g = makeDemoGraph();
  const st = P.layoutGraph(g, P.newLayout());
  const main = st.pos.get('main');
  const direct = g.agents.filter((a) => a.kind === 'direct').map((a) => st.pos.get(a.id));
  const wf = g.workflows[0];
  const byPhase = wf.phases.map((ph) => g.agents.filter((a) => a.workflowId === wf.id && a.phase === ph).map((a) => st.pos.get(a.id).x));
  assert.ok(direct.every((p) => p.x > main.x));
  const avg = (xs) => xs.reduce((s, x) => s + x, 0) / xs.length;
  assert.ok(avg(byPhase[0]) > Math.max(...direct.map((p) => p.x)));
  for (let i = 1; i < byPhase.length; i++) assert.ok(avg(byPhase[i]) > avg(byPhase[i - 1]), 'phase order');
  // spread vertically and in depth, not a flat line
  const ys = byPhase[2].length;
  assert.ok(ys > 1);
  const zs = g.agents.filter((a) => a.workflowId === wf.id && a.phase === wf.phases[2]).map((a) => st.pos.get(a.id).z);
  assert.ok(Math.max(...zs) - Math.min(...zs) > 10);
});

test('a new session resets the layout', () => {
  const st = P.layoutGraph(makeDemoGraph({ small: true }), P.newLayout());
  P.layoutGraph({ session: 'other', agents: [{ id: 'main', kind: 'main' }, { id: 'z', kind: 'direct', parentId: 'main' }], workflows: [], edges: [] }, st);
  assert.equal(st.pos.size, 2);
});

test('project: target at the centre, near-flat default pitch, behind camera is null', () => {
  const cam = P.newCamera();
  assert.ok(Math.abs(cam.pitch + 15 * Math.PI / 180) < 1e-9);
  assert.equal(cam.yaw, 0);
  const c = P.project({ x: 0, y: 0, z: 0 }, cam, 800, 600);
  assert.equal(c.x, 400); assert.equal(c.y, 300);
  const right = P.project({ x: 100, y: 0, z: 0 }, cam, 800, 600);
  assert.ok(right.x > 400);
  assert.equal(P.project({ x: 0, y: 0, z: -1e6 }, { ...cam, pitch: 0 }, 800, 600), null);
});

test('fitCamera keeps every point on screen', () => {
  const st = P.layoutGraph(makeDemoGraph(), P.newLayout());
  const pts = [...st.pos.values()];
  const cam = P.fitCamera(pts, P.newCamera(), 900, 600);
  assert.equal(cam.baseZoom, cam.zoom);
  for (const p of pts) {
    const q = P.project(p, cam, 900, 600);
    assert.ok(q.x >= 0 && q.x <= 900 && q.y >= 0 && q.y <= 600);
  }
});
