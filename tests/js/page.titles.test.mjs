// WP-11 session titles on the page: title as the main line, project below,
// presentation mode hides titles everywhere (cards, heading, tree, map, detail, search).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  initialState, reduce, sessionLabel, mainLabel, viewGraph, createViewer, searchMatches, flattenTree,
} from '../../ai_agent_monitoring/static/store.js';
import { graph, session, mainAgent } from './page-helpers.mjs';

const TITLE = 'Synthetic client title';

function titledGraph() {
  const g = graph('s1');
  g.agents[0] = mainAgent({ name: TITLE });   // as the server sends it
  return g;
}

function state(presentation, over = {}) {
  let s = reduce(initialState({ presentation }), { type: 'sessions', payload: { sessions: [session('s1', { title: TITLE })] } });
  s = reduce(s, { type: 'selectSession', id: 's1' });
  return reduce({ ...s, ...over }, { type: 'graph', graph: titledGraph() });
}

test('sessionLabel: title, else project; project only in presentation mode', () => {
  assert.equal(sessionLabel(session('a', { title: TITLE }), false), TITLE);
  assert.equal(sessionLabel(session('a', { title: TITLE }), true), 'proj-a');
  assert.equal(sessionLabel(session('a'), false), 'proj-a');           // older server: no title field
  assert.equal(sessionLabel(session('a', { title: '' }), false), 'proj-a');
  assert.equal(sessionLabel(session('a', { title: 7 }), false), 'proj-a');
  assert.equal(sessionLabel(null, false), '');
});

test('mainLabel falls back to the graph name, never to it in presentation mode', () => {
  assert.equal(mainLabel(null, { name: TITLE }, false), TITLE);
  assert.equal(mainLabel(null, { name: TITLE }, true), 'main session');
  assert.equal(mainLabel(session('a', { project: '' , title: TITLE }), { name: TITLE }, true), 'main session');
  assert.equal(mainLabel(null, null, false), 'main session');
});

test('viewGraph swaps only the main name and keeps the object when nothing changes', () => {
  const g = titledGraph();
  assert.equal(viewGraph(g, session('s1', { title: TITLE }), false), g);
  const v = viewGraph(g, session('s1', { title: TITLE }), true);
  assert.notEqual(v, g);
  assert.equal(v.agents[0].name, 'proj-s1');
  assert.equal(v.agents[1], g.agents[1]);
  assert.equal(g.agents[0].name, TITLE);                                 // input untouched
  assert.equal(viewGraph(null, null, true), null);
  const noMain = { ...g, agents: g.agents.slice(1) };
  assert.equal(viewGraph(noMain, null, true), noMain);
});

test('presentation mode: no title in the view graph, tree rows or search', () => {
  const view = createViewer();
  const on = view(state(true));
  assert.ok(!JSON.stringify(on.graph).includes(TITLE));
  assert.ok(!JSON.stringify(flattenTree(on)).includes(TITLE));
  assert.equal(searchMatches(on.graph, 'client').length, 0);
  assert.equal(searchMatches(on.graph, 'proj-s1').length, 1);
  const off = view(state(false));
  assert.equal(off.graph.agents[0].name, TITLE);
  assert.equal(searchMatches(off.graph, 'client')[0].id, 'main');      // search matches titles
});

test('viewer is memoised: same graph object while nothing relevant changes', () => {
  const view = createViewer();
  const s = state(true);
  const a = view(s);
  const b = view({ ...s, search: 'x' });
  assert.equal(a.graph, b.graph);
  const c = view({ ...s, presentation: false });
  assert.equal(c.graph, s.graph);                                       // no swap needed: raw graph
  const d = view({ ...s, sessions: [session('s1', { title: 'Synthetic other' })], presentation: false });
  assert.equal(d.graph.agents[0].name, 'Synthetic other');
});

test('app.js renders from the view state and labels cards with sessionLabel', () => {
  const src = readFileSync(new URL('../../ai_agent_monitoring/static/app.js', import.meta.url), 'utf8');
  assert.match(src, /const s = view\(raw\);/);
  assert.match(src, /sessionLabel\(x, s\.presentation\)/);
  assert.match(src, /sessionLabel\(session, s\.presentation\)/);
  assert.match(src, /searchMatches\(ui\.view\.graph/);
  assert.match(src, /renderDetail\(ui\.view\)/);
  assert.match(src, /s\.presentation !== prev\.presentation\) renderSessions\(s\)/);
  assert.doesNotMatch(src, /x\.project \|\| 'unknown'/);
  assert.doesNotMatch(src, /store\.state\.graph, store\.state\.search/);
});
