// WP-06 / WP-08: flat 2D layout (append-only, sub-column wrap), view transform and fit. Run: node --test 'tests/js/*.test.mjs'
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
  const nested = g.agents.filter((a) => a.kind === 'nested').map((a) => st.pos.get(a.id));
  const wf = g.workflows[0];
  const byPhase = wf.phases.map((ph) => g.agents.filter((a) => a.workflowId === wf.id && a.phase === ph).map((a) => st.pos.get(a.id).x));
  assert.deepEqual({ ...main }, { x: 0, y: 0 });
  assert.ok(direct.every((p) => p.x > main.x));
  assert.ok(Math.min(...nested.map((p) => p.x)) > Math.max(...direct.map((p) => p.x)), 'nested block right of the direct block');
  assert.ok(Math.min(...byPhase[0]) > Math.max(...nested.map((p) => p.x)), 'workflows right of everything else');
  for (let i = 1; i < byPhase.length; i++) assert.ok(Math.min(...byPhase[i]) > Math.max(...byPhase[i - 1]), 'phase order');
  // flat: no depth coordinate at all
  assert.ok([...st.pos.values()].every((p) => Object.keys(p).sort().join() === 'x,y'));
});

test('no two dots share a place', () => {
  const g = makeDemoGraph();
  const st = P.layoutGraph(g, P.newLayout());
  const seen = new Set([...st.pos.values()].map((p) => p.x + ',' + p.y));
  assert.equal(seen.size, g.agents.length);
});

test('tall phase columns wrap into sub-columns (254-agent workflow stays readable)', () => {
  const g = makeDemoGraph();
  const st = P.layoutGraph(g, P.newLayout());
  const wf = g.workflows[1]; // repo-audit: Scan 120, Review 96, Judge 38
  const pts = (ph) => g.agents.filter((a) => a.workflowId === wf.id && a.phase === ph).map((a) => st.pos.get(a.id));
  const scan = pts('Scan');
  const xs = new Set(scan.map((p) => p.x)), ys = new Set(scan.map((p) => p.y));
  assert.equal(xs.size, Math.ceil(120 / P.L.PHASE_ROWS), 'sub-columns');
  assert.equal(ys.size, P.L.PHASE_ROWS, 'rows per sub-column');
  assert.equal(new Set(pts('Judge').map((p) => p.x)).size, 2);
  // the next phase starts after the last sub-column, with room for labels
  assert.ok(Math.min(...pts('Review').map((p) => p.x)) - Math.max(...xs) >= P.L.PHASE_GAP);
  // phase span covers its sub-columns, centred on the lane
  const s = P.phaseSpan(st, wf, 0);
  assert.equal(s.left, Math.min(...xs)); assert.equal(s.right, Math.max(...xs));
  // direct agents wrap too
  const dx = new Set(g.agents.filter((a) => a.kind === 'direct').map((a) => st.pos.get(a.id).x));
  assert.equal(dx.size, Math.ceil(150 / P.L.DIRECT_ROWS));
});

test('gridCell: fills sub-columns, then grows below inside the frozen width', () => {
  assert.deepEqual(P.gridCell(0, 4, 2), { col: 0, row: 0 });
  assert.deepEqual(P.gridCell(5, 4, 2), { col: 1, row: 1 });
  assert.deepEqual(P.gridCell(8, 4, 2), { col: 0, row: 4 });
  assert.deepEqual(P.gridCell(9, 4, 2), { col: 1, row: 4 });
  assert.deepEqual(P.gridCell(9, 4, 0), { col: 2, row: 1 }, 'no cap: keeps adding sub-columns');
  assert.deepEqual([0, 1, 2, 3, 4].map(P.alt), [0, 1, -1, 2, -2]);
});

test('late direct agents never land inside the workflow lanes', () => {
  const g = makeDemoGraph({ direct: 10, nested: 0 });
  const st = P.layoutGraph(g, P.newLayout());
  const wfLeft = Math.min(...g.agents.filter((a) => a.workflowId).map((a) => st.pos.get(a.id).x));
  const more = makeDemoGraph({ direct: 200, nested: 0 });
  P.layoutGraph(more, st);
  const directX = more.agents.filter((a) => a.kind === 'direct').map((a) => st.pos.get(a.id).x);
  assert.ok(Math.max(...directX) < wfLeft - 100);
});

test('a new session resets the layout', () => {
  const st = P.layoutGraph(makeDemoGraph({ small: true }), P.newLayout());
  P.layoutGraph({ session: 'other', agents: [{ id: 'main', kind: 'main' }, { id: 'z', kind: 'direct', parentId: 'main' }], workflows: [], edges: [] }, st);
  assert.equal(st.pos.size, 2);
});

test('project / unproject: a flat scale + translate', () => {
  const cam = { zoom: 2, baseZoom: 2, tx: 10, ty: -5 };
  const c = P.project({ x: 10, y: -5 }, cam, 800, 600);
  assert.equal(c.x, 400); assert.equal(c.y, 300);
  const q = P.project({ x: 60, y: 20 }, cam, 800, 600);
  assert.equal(q.x, 500); assert.equal(q.y, 350);
  assert.deepEqual(P.unproject(500, 350, cam, 800, 600), { x: 60, y: 20 });
  assert.deepEqual(Object.keys(P.newCamera()).sort(), ['baseZoom', 'tx', 'ty', 'zoom']);
});

test('zoomAt keeps the point under the pointer still', () => {
  const cam = { zoom: 1, baseZoom: 1, tx: 0, ty: 0 };
  const before = P.unproject(650, 120, cam, 800, 600);
  const z = P.zoomAt(cam, 1.7, 650, 120, 800, 600, 0.1, 10);
  assert.equal(z.zoom, 1.7);
  const after = P.unproject(650, 120, z, 800, 600);
  assert.ok(Math.abs(after.x - before.x) < 1e-9 && Math.abs(after.y - before.y) < 1e-9);
  assert.equal(P.zoomAt(cam, 100, 0, 0, 800, 600, 0.1, 10).zoom, 10, 'clamped');
});

test('fit includes labels and headings: nothing is clipped at the edges', () => {
  const g = makeDemoGraph();
  const st = P.layoutGraph(g, P.newLayout());
  for (const expanded of [[], ['wf_c0nf1g7a']]) {
    const sc = P.buildScene(g, st, { expanded });
    const boxes = P.sceneBoxes(sc, st, 1);
    for (const [w, h] of [[900, 600], [390, 500], [1440, 760]]) {
      const v = P.fitView(boxes, w, h);
      for (const b of boxes) {
        const p = P.project(b, v, w, h);
        assert.ok(p.x - b.l >= -0.5 && p.x + b.r <= w + 0.5, 'x clipped at ' + w);
        assert.ok(p.y - b.t >= -0.5 && p.y + b.b <= h + 0.5, 'y clipped at ' + h);
      }
    }
  }
  // the label of the right-most item makes the fit tighter than dots alone
  const sc = P.buildScene(g, st, {});
  const dotsOnly = P.fitView(sc.items.map((i) => ({ x: i.pos.x, y: i.pos.y, l: 0, r: 0, t: 0, b: 0 })), 900, 600);
  assert.ok(P.fitView(P.sceneBoxes(sc, st, 1), 900, 600).zoom < dotsOnly.zoom);
  // headings of an open workflow are in the boxes
  assert.ok(P.headings(P.buildScene(g, st, { expanded: ['wf_c0nf1g7a'] }), st).some((h) => h.text === '3 Verify'));
  // a finished main session still gets its (left-side) label room
  const g2 = makeDemoGraph({ allDone: true }); g2.agents[0].status = 'done';
  const st2 = P.layoutGraph(g2, P.newLayout());
  const mb = P.sceneBoxes(P.buildScene(g2, st2, {}), st2, 1).find((b) => b.x === 0 && b.y === 0);
  assert.ok(mb.l > 60, 'main label room on the left');
  // insets (page overlays): everything stays inside the uncovered part
  const boxes = P.sceneBoxes(sc, st, 1);
  const vi = P.fitView(boxes, 900, 600, { insets: { top: 80, bottom: 60 } });
  for (const b of boxes) {
    const p = P.project(b, vi, 900, 600);
    assert.ok(p.y - b.t >= 80 - 0.5 && p.y + b.b <= 540 + 0.5, 'clear of the overlays');
  }
  assert.ok(P.fitView(boxes, 900, 600, { insets: { top: 400, bottom: 400 } }).zoom > 0, 'oversized insets are ignored');
  assert.equal(P.fitView([], 900, 600), null);
  assert.equal(P.fitView([{ x: 0, y: 0, l: 4, r: 4, t: 4, b: 4 }], 900, 600, { maxZoom: 2 }).zoom, 2, 'one dot: capped zoom');
});

test('a growing workflow pushes the lanes below it down as a whole; its own dots never move', () => {
  const wfAgents = (wf, n, ph) => Array.from({ length: n }, (_, i) => ({ id: wf + '-' + i, parentId: 'main', kind: 'workflow', name: wf + i, status: 'working', phase: ph, workflowId: wf, family: 'opus' }));
  const build = (na) => {
    const a = wfAgents('wa', na, 'P1'), b = wfAgents('wb', 4, 'Q1');
    return { session: 's', agents: [{ id: 'main', kind: 'main' }, ...a, ...b], edges: [],
      workflows: [{ id: 'wa', name: 'a', phases: ['P1'], agentIds: a.map((x) => x.id), total: a.length },
        { id: 'wb', name: 'b', phases: ['Q1'], agentIds: b.map((x) => x.id), total: b.length }] };
  };
  const ys = (st, wf, n) => Array.from({ length: n }, (_, i) => st.pos.get(wf + '-' + i).y);
  const st = P.layoutGraph(build(4), P.newLayout());
  const aBefore = Array.from({ length: 4 }, (_, i) => ({ ...st.pos.get('wa-' + i) }));
  const bBefore = Array.from({ length: 4 }, (_, i) => ({ ...st.pos.get('wb-' + i) }));
  for (let n = 5; n <= 40; n++) {
    P.layoutGraph(build(n), st);
    assert.ok(Math.max(...ys(st, 'wa', n)) < Math.min(...ys(st, 'wb', 4)) - P.L.ROW, 'lanes overlap at ' + n);
    // the next lane's headings sit below the growing lane's lowest dot too
    const hb = P.phaseSpan(st, { id: 'wb', phases: ['Q1'] }, 0).top;
    assert.ok(hb - Math.max(...ys(st, 'wa', n)) >= P.L.LANE_GAP / 2, 'heading clear at ' + n);
  }
  aBefore.forEach((p, i) => assert.deepEqual({ ...st.pos.get('wa-' + i) }, p, 'growing lane dot moved'));
  // the lane below moved as a whole: same x, every dot by the same amount
  const d = st.pos.get('wb-0').y - bBefore[0].y;
  assert.ok(d > 0);
  bBefore.forEach((p, i) => assert.deepEqual({ ...st.pos.get('wb-' + i) }, { x: p.x, y: p.y + d }));
});

test('fit boxes: a dot that can be labelled reserves the label height; a done dot only its radius', () => {
  const g = makeDemoGraph();
  const st = P.layoutGraph(g, P.newLayout());
  const sc = P.buildScene(g, st, {});
  const boxes = P.sceneBoxes(sc, st, 1);
  const at = (id) => { const it = sc.items.find((i) => i.id === id); return boxes.find((b) => b.x === it.pos.x && b.y === it.pos.y); };
  const failed = g.agents.find((a) => a.kind === 'direct' && a.status === 'failed').id;
  const done = g.agents.find((a) => a.kind === 'direct' && a.status === 'done').id;
  assert.ok(at(failed).t >= 16 && at(failed).b >= 20, 'two-line label height');
  assert.ok(at(failed).r > 60, 'label width');
  const d = at(done);
  assert.equal(d.t, d.r); assert.equal(d.b, d.r); assert.ok(d.t < 10);
});
