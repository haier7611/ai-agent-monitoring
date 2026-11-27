/* Dev only: synthetic graph for tests/js/map-demo.html and the map tests (WP-06).
 * About 500 agents: main, direct and nested agents, 3 workflows (60, 254 and 6 agents).
 * Names are invented; no real data. Classic script: sets globalThis.makeDemoGraph. */
(function (root) {
  'use strict';
  function makeDemoGraph(opts) {
    opts = opts || {};
    var seed = opts.seed || 7;
    function rnd() { seed = (seed * 9301 + 49297) % 233280; return seed / 233280; }
    var families = [['opus', 'claude-opus-5-5'], ['sonnet', 'claude-sonnet-5'], ['haiku', 'claude-haiku-5'], ['fable', 'claude-fable-1']];
    function fam(bias) {
      var r = rnd();
      var f = bias != null && r < 0.6 ? families[bias] : families[Math.floor(rnd() * 4)];
      return { family: f[0], model: f[1] };
    }
    var now = 1795000000;
    var agents = [], edges = [], workflows = [];
    function agent(id, parentId, kind, name, status, extra) {
      var f = fam(extra && extra.bias);
      var a = {
        id: id, parentId: parentId, kind: kind, name: name, type: kind === 'workflow' ? 'workflow-agent' : 'general-purpose',
        model: f.model, family: f.family, status: status, phase: null, workflowId: null,
        startedAt: now - Math.round(rnd() * 5000), lastActivity: now - Math.round(rnd() * 600), endedAt: null,
        tokens: { in: Math.round(rnd() * 9000), out: Math.round(rnd() * 4000), cacheRead: Math.round(rnd() * 90000), cacheWrite: Math.round(rnd() * 9000) }
      };
      if (extra) { for (var k in extra) if (k !== 'bias') a[k] = extra[k]; }
      agents.push(a);
      if (parentId) edges.push({ from: parentId, to: id, kind: 'started', count: 1, summary: '' });
      return a;
    }
    var main = agent('main', null, 'main', 'Main session', opts.allDone ? 'idle' : 'working', { bias: 0 });
    main.model = 'claude-opus-5-5'; main.family = 'opus';

    var words = ['plan', 'notes', 'audit', 'review', 'draft', 'check', 'scan', 'index', 'report', 'triage', 'summary', 'dns', 'tests', 'docs', 'build', 'lint'];
    var topics = ['network', 'storage', 'billing', 'login', 'search', 'backup', 'mail', 'invoice', 'mobile', 'cache', 'queue', 'routing'];
    var nDirect = opts.direct == null ? 150 : opts.direct;
    var directIds = [];
    for (var i = 0; i < nDirect; i++) {
      var st = 'done';
      if (!opts.allDone) {
        if (i === 17 || i === 88) st = 'failed';
        else if (i === 40 || i === 121) st = 'quiet';
        else if (i === 60) st = 'abandoned';
        else if (i > nDirect - 9) st = 'working';
        else if (i === nDirect - 10) st = 'waiting';
      }
      var id = 'a' + (1000 + i).toString(16) + 'f3c9e1';
      agent(id, 'main', 'direct', topics[i % topics.length] + ' ' + words[(i * 7) % words.length] + (i > 23 ? ' ' + (i + 1) : ''), st);
      directIds.push(id);
    }
    var nNested = opts.nested == null ? 30 : opts.nested;
    for (var j = 0; j < nNested; j++) {
      var parent = directIds[(j * 13) % Math.max(1, directIds.length)];
      agent('n' + (2000 + j).toString(16) + 'b7d2a', parent, 'nested', 'helper ' + words[j % words.length] + ' ' + (j + 1),
        !opts.allDone && j === 29 ? 'working' : 'done');
    }

    function workflow(runId, name, phases, bias) {
      var wf = { id: runId, name: name, phases: phases.map(function (p) { return p[0]; }), agentIds: [], done: 0, total: 0 };
      phases.forEach(function (p, k) {
        var statuses = [];
        Object.keys(p[2]).forEach(function (s) { for (var q = 0; q < p[2][s]; q++) statuses.push(opts.allDone ? 'done' : s); });
        for (var n = 0; n < p[1]; n++) {
          var aid = runId.slice(3, 9) + '-' + k + '-' + n + 'e4';
          var s = statuses[n] || 'done';
          agent(aid, 'main', 'workflow', p[0].toLowerCase() + '-' + String(n + 1).padStart(2, '0'), s,
            { phase: p[0], workflowId: runId, bias: bias + (k % 2) });
          wf.agentIds.push(aid);
          if (s === 'done') wf.done++;
        }
      });
      wf.total = wf.agentIds.length;
      for (var h = 0; h < phases.length - 1; h++) edges.push({ from: runId + ':' + h, to: runId + ':' + (h + 1), kind: 'handover', count: 1, summary: '' });
      workflows.push(wf);
    }
    workflow('wf_c0nf1g7a', 'config-review', [
      ['Extract', 16, { done: 16 }], ['Cross-check', 12, { done: 11, failed: 1 }],
      ['Verify', 24, { working: 9, quiet: 1, done: 14 }], ['Judge', 8, opts.denseQuiet ? { quiet: 8 } : { waiting: 8 }]], 1);
    if (!opts.small) {
      workflow('wf_r3p0aud1', 'repo-audit', [
        ['Scan', 120, { done: 120 }], ['Review', 96, { done: 96 }], ['Judge', 38, { done: 38 }]], 2);
    }
    workflow('wf_d0cswp3e', 'docs-sweep', [['Draft', 3, { done: 3 }], ['Edit', 2, { working: 1, done: 1 }], ['Check', 1, { waiting: 1 }]], 1);

    edges.push({ from: 'main', to: directIds[nDirect - 3] || 'main', kind: 'message', count: 2, summary: 'add the MX records for the test domain' });
    edges.push({ from: directIds[nDirect - 3] || 'main', to: 'main', kind: 'message', count: 1, summary: 'records added, waiting on TTL' });
    edges.push({ from: 'main', to: 'c0nf1g-2-3e4', kind: 'message', count: 3, summary: 're-check finding 12' });
    edges.push({ from: 'main', to: 'd0cswp-1-0e4', kind: 'message', count: 1, summary: 'use British spelling' });
    return { session: opts.session || 'demo-session-0001', live: true, agents: agents, workflows: workflows, edges: edges };
  }
  root.makeDemoGraph = makeDemoGraph;
})(typeof globalThis !== 'undefined' ? globalThis : this);
