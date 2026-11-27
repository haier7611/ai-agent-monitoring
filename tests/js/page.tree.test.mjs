// WP-05 tree flattening, virtual window, attention list, search, filters, sessions.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  initialState, flattenTree, virtualWindow, attentionList, matchesSearch, passesFilter, dimPredicate,
  searchMatches, visibleSessions, idleSummary, isIdleHolding, formatDuration, formatMB, formatTokens,
  truncate, agentDuration, MAX_ATTENTION_ROWS, MAX_SESSION_CARDS, blankDetail,
} from '../../ai_agent_monitoring/static/store.js';
import { agent, graph, session } from './page-helpers.mjs';

const st = (g, over = {}) => ({ ...initialState(), selectedSession: g && g.session, graph: g, ...over });

test('attention list: failed then quiet, main never included', () => {
  const g = graph('s', { direct: 0, extra: [
    agent('q1', { status: 'quiet' }), agent('f1', { status: 'failed' }), agent('w1', { status: 'working' }),
    agent('f2', { status: 'failed', kind: 'workflow', workflowId: 'x' }),
  ] });
  g.agents[0].status = 'quiet';   // main is never "needs attention"
  assert.deepEqual(attentionList(g).map((a) => a.id), ['f1', 'f2', 'q1']);
  assert.deepEqual(attentionList(null), []);
});

test('tree: attention pinned first, then main, direct group, workflows', () => {
  const g = graph('s', { direct: 2, workflows: [['small', ['A', 'B'], 2], ['big', ['X'], 9]], extra: [agent('bad', { status: 'failed' })] });
  const rows = flattenTree(st(g));
  const types = rows.map((r) => r.type);
  assert.equal(types[0], 'attn-head');
  assert.equal(rows[1].id, 'bad');
  assert.equal(types[2], 'main');
  assert.equal(types[3], 'group');
  assert.equal(rows[3].count, 3);
  // small workflow (4 agents) open with 2 phases, big (9) collapsed
  const wfRows = rows.filter((r) => r.type === 'workflow');
  assert.deepEqual(wfRows.map((r) => [r.workflow.name, r.open, r.ord]), [['small', true, 1], ['big', false, 2]]);
  assert.deepEqual(rows.filter((r) => r.type === 'phase').map((r) => r.label), ['1 A', '2 B']);
  assert.equal(rows.filter((r) => r.type === 'agent' && r.agent.workflowId === 'wf_1').length, 0);
  // "bad" appears in the attention group and in its own place
  assert.equal(rows.filter((r) => r.id === 'bad').length, 2);
});

test('tree: expanding the big workflow shows its agents under the phase', () => {
  const g = graph('s', { direct: 0, workflows: [['big', ['X', 'Y'], 5]] });
  const rows = flattenTree(st(g, { expanded: { wf_0: true } }));
  const firstPhase = rows.findIndex((r) => r.type === 'phase');
  assert.equal(rows[firstPhase + 1].agent.phase, 'X');
  assert.equal(rows.filter((r) => r.type === 'agent').length, 10);
  assert.equal(rows.find((r) => r.type === 'workflow').open, true);
});

test('tree: nested agents sit under their parent; cycles do not loop', () => {
  const g = graph('s', { direct: 1, extra: [agent('n1', { parentId: 'd0', kind: 'nested' }), agent('c1', { parentId: 'c2', kind: 'nested' }), agent('c2', { parentId: 'c1', kind: 'nested' })] });
  const rows = flattenTree(st(g));
  const i = rows.findIndex((r) => r.id === 'd0');
  assert.equal(rows[i + 1].id, 'n1');
  assert.equal(rows[i + 1].depth, 2);
  assert.equal(rows.filter((r) => r.id === 'c1').length, 1);
  assert.equal(rows.filter((r) => r.id === 'c2').length, 1);
});

test('tree: empty for no graph or an agent-less graph', () => {
  assert.deepEqual(flattenTree(st(null)), []);
  assert.deepEqual(flattenTree(st({ session: 's', agents: [], workflows: [], edges: [] })), []);
});

test('tree: pinned attention group is bounded', () => {
  const extra = Array.from({ length: MAX_ATTENTION_ROWS + 50 }, (_, i) => agent('f' + i, { status: 'failed' }));
  const rows = flattenTree(st(graph('s', { direct: 0, extra })));
  assert.equal(rows[0].count, MAX_ATTENTION_ROWS + 50);
  assert.equal(rows.filter((r) => r.key.startsWith('att:')).length, MAX_ATTENTION_ROWS);
});

test('virtual window: 500 agents fully expanded keeps DOM rows bounded', () => {
  const g = graph('s', { direct: 20, workflows: [['a', ['P1', 'P2', 'P3', 'P4'], 60], ['b', ['Q1', 'Q2'], 120]] });
  assert.ok(g.agents.length > 500);
  const rows = flattenTree(st(g, { expanded: { wf_0: true, wf_1: true } }));
  assert.ok(rows.length > 500);
  for (const top of [0, 5000, rows.length * 34]) {
    const { start, end } = virtualWindow(top, 380, 34, rows.length);
    assert.ok(end - start <= Math.ceil(380 / 34) + 12, 'bounded window ' + (end - start));
    assert.ok(start >= 0 && end <= rows.length);
  }
  assert.deepEqual(virtualWindow(0, 380, 34, 0), { start: 0, end: 0 });
  assert.deepEqual(virtualWindow(-50, 100, 50, 3, 0), { start: 0, end: 2 });
});

test('search matches name, model, family label and status, case-insensitive', () => {
  const a = agent('x', { name: 'Review Docs', model: 'claude-haiku-5-5', family: 'haiku', status: 'quiet' });
  for (const q of ['review', 'HAIKU', 'quiet', 'claude-haiku', '  docs ']) assert.ok(matchesSearch(a, q), q);
  assert.equal(matchesSearch(a, 'opus'), false);
  assert.ok(matchesSearch(a, ''));
  const g = graph('s', { direct: 5 });
  assert.equal(searchMatches(g, 'task d', 2).length, 2);
  assert.deepEqual(searchMatches(g, ''), []);
});

test('filters and search dim via one predicate; null when nothing applies', () => {
  assert.equal(dimPredicate(initialState()), null);
  const p = dimPredicate({ ...initialState(), filter: 'attention' });
  assert.equal(p(agent('a', { status: 'failed' })), true);
  assert.equal(p(agent('b', { status: 'done' })), false);
  assert.equal(p(agent('main', { kind: 'main', status: 'quiet' })), false);
  const q = dimPredicate({ ...initialState(), filter: 'working', search: 'sonnet' });
  assert.equal(q(agent('c', { status: 'working' })), true);
  assert.equal(q(agent('d', { status: 'working', family: 'opus', model: 'claude-opus-5-5' })), false);
  assert.equal(passesFilter(agent('e'), 'all'), true);
});

test('sessions: live first, recent or RAM sort, idle-over-1-h filter and summary', () => {
  const now = 100000;
  const list = [
    session('ended', { live: false, state: 'ended', idleSince: now - 10, rssKB: null }),
    session('old', { state: 'idle', idleSince: now - 7200, rssKB: 50000 }),
    session('new', { state: 'working', idleSince: now - 5, rssKB: 20000 }),
    session('idleNoRam', { state: 'idle', idleSince: now - 9000, rssKB: null }),
  ];
  const s = { ...initialState(), sessions: list };
  assert.deepEqual(visibleSessions(s, now).map((x) => x.id), ['new', 'old', 'idleNoRam', 'ended']);
  assert.deepEqual(visibleSessions({ ...s, sort: 'ram' }, now).map((x) => x.id), ['old', 'new', 'idleNoRam', 'ended']);
  assert.deepEqual(visibleSessions({ ...s, sessionFilter: 'idle' }, now).map((x) => x.id), ['old']);
  assert.deepEqual(idleSummary(list, now), { count: 1, kb: 50000 });
  assert.equal(isIdleHolding(list[0], now), false);
});

test('formatters', () => {
  assert.equal(formatDuration(5), '5s');
  assert.equal(formatDuration(125), '2m');
  assert.equal(formatDuration(3 * 3600 + 120), '3h 2m');
  assert.equal(formatDuration(26 * 3600), '1d 2h');
  assert.equal(formatDuration(null), '-');
  assert.equal(formatMB(32512), '32 MB');
  assert.equal(formatMB(5000), '4.9 MB');
  assert.equal(formatMB(undefined), '-');
  assert.equal(formatTokens(1257467), '1.3M');
  assert.equal(formatTokens(2352), '2.4k');
  assert.equal(formatTokens(12), '12');
  assert.equal(truncate('abcdef', 4), 'abc…');
  assert.equal(agentDuration(agent('x', { startedAt: 10, endedAt: null }), 70), 60);
  assert.equal(agentDuration(agent('x', { startedAt: null }), 70), null);
});

test('session cards are capped at MAX_SESSION_CARDS', () => {
  const sessions = Array.from({ length: MAX_SESSION_CARDS + 50 }, (_, i) => session('s' + i, { idleSince: i }));
  const list = visibleSessions({ ...initialState(), sessions }, 1e6);
  assert.equal(list.length, MAX_SESSION_CARDS);
  assert.equal(list[0].id, 's' + (MAX_SESSION_CARDS + 49), 'most recent kept');
});

test('blankDetail empties every text node (nothing kept after deselect)', () => {
  const made = [];
  const node = (text) => { const n = { textContent: text, kids: 2, replaceChildren() { this.kids = 0; this.textContent = ''; } }; made.push(n); return n; };
  const plain = { textContent: 'secret result' };
  blankDetail([node('task text'), node('steps'), plain, null]);
  for (const n of made) { assert.equal(n.textContent, ''); assert.equal(n.kids, 0); }
  assert.equal(plain.textContent, '');
});
