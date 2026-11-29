/* AI Agent Monitoring - flat 2D agent map (WP-08, spec 4.4, ADR-012).
 *
 * Classic script (no ES module): sets globalThis.AgentMap. No dependencies, Canvas2D only.
 *
 *   const map = AgentMap.create(canvas, { onSelect(id|null), onHover(id|null), insets() })
 *   map.setGraph(graph); map.setSelection(id|null); map.setDim(pred|null)
 *   map.setReducedMotion(bool); map.setPresentation(bool)
 *   map.fit(); map.collapseAll(); map.destroy()
 *   extras for the page buttons: map.zoomIn(); map.zoomOut(); map.reset(); map.expand(workflowId)
 *   optional create option insets() -> {top, right, bottom, left}: CSS px covered by page overlays
 *
 * Flat view: a scale + translate only. Drag pans, wheel / pinch zooms around the pointer.
 * The pure functions (layout, view, fit, scene, labels, edges, clusters, gating) are in
 * AgentMap.pure so `node --test 'tests/js/*.test.mjs'` can cover them without a browser.
 */
(function (root) {
  'use strict';

  // ---------------------------------------------------------------- constants
  var FAMILY_COLOURS = {
    opus: '#A78BFA', fable: '#F472B6', sonnet: '#2DD4BF', haiku: '#A3E635',
    other: '#CBD5E1', unknown: '#CBD5E1'
  };
  var FAMILY_NAMES = { opus: 'Opus', fable: 'Fable', sonnet: 'Sonnet', haiku: 'Haiku' };
  var CLUSTER_MIN = 9;           // a workflow with more than 8 agents is a cluster
  var MAX_EXPANDED = 2;
  var MAX_LABELS = 12;
  var MAX_CLUSTER_LABELS = 6;    // cluster labels sit outside the 12-label budget
  var NAME_MAX = 22;
  var DONE_LABEL_ZOOM = 1.6;
  var ANIM_MS = 100;             // 10 fps pulse while something is working
  var PULSE_S = 1.6;             // seconds per pulse
  var DPR_CAP = 1.5;
  var BG = '#070B16';

  // Layout grid, world units (1 unit = 1 px at zoom 1).
  var L = {
    ROW: 18,          // vertical step between dots in a column
    SUB: 18,          // horizontal step between sub-columns
    DIRECT_X: 90,     // first direct-agent column (main is at x = 0)
    DIRECT_ROWS: 24,  // a direct column wraps after this many dots
    PHASE_ROWS: 20,   // a phase column wraps into a new sub-column after this many dots
    NESTED_GAP: 80,   // gap between the direct block and the nested block
    WF_GAP: 190,      // gap before the workflow lanes (room for labels)
    PHASE_GAP: 170,   // gap between the last sub-column of a phase and the next phase
    LANE_GAP: 96,     // vertical gap between workflow lanes (room for the headings)
    HEAD: 22,         // phase heading distance above the top dot, in screen px
    TITLE: 36         // workflow title distance above the top dot, in screen px
  };
  var R = { DOT: 4, MAIN: 7, CLUSTER: 11 };

  // priority order (spec 4.4): failed > quiet > selected > search match > main > working > waiting > cluster > done
  var PRI = { failed: 0, quiet: 1, selected: 2, match: 3, main: 4, working: 5, waiting: 6, cluster: 7, done: 8 };

  // ---------------------------------------------------------------- pure: helpers
  function hasOwn(o, k) { return k != null && Object.prototype.hasOwnProperty.call(o, k); }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  function cutName(name, max) {
    max = max || NAME_MAX;
    var s = String(name == null ? '' : name);
    return s.length > max ? s.slice(0, max - 1) + '…' : s;
  }

  function familyName(agent) {
    var f = agent && agent.family;
    if (hasOwn(FAMILY_NAMES, f)) return FAMILY_NAMES[f];
    return (agent && agent.model && agent.model !== 'unknown') ? agent.model : 'unknown model';
  }

  // Row index -> offset from the centre row: 0, +1, -1, +2, -2 ... (a column grows both ways).
  function alt(r) { return r === 0 ? 0 : (r % 2 ? (r + 1) / 2 : -r / 2); }

  // Index j in a block of `cols` sub-columns of `rows` dots -> {col, row}; once full, rows keep
  // growing below in every sub-column (append-only: an index never changes place).
  function gridCell(j, rows, cols) {
    if (!cols || j < cols * rows) return { col: Math.floor(j / rows), row: j % rows };
    var o = j - cols * rows;
    return { col: o % cols, row: rows + Math.floor(o / cols) };
  }

  // ---------------------------------------------------------------- pure: layout
  // Deterministic and append-only: a position, once given to an agent id, never changes.
  // Left to right: main, direct agents (sub-columns), nested agents, workflow lanes (phase columns).
  function newLayout() {
    return { session: null, pos: new Map(), direct: 0, directCap: 0,
      nestedX: null, nestedCap: 0, nestedMaxCol: -1, cells: new Set(), ncol: new Map(),
      wfX: null, wfs: new Map(), laneOrder: [], lanesTop: null };
  }

  function directRight(st) {
    var cols = st.directCap || Math.max(1, Math.ceil(st.direct / L.DIRECT_ROWS));
    return L.DIRECT_X + (cols - 1) * L.SUB;
  }
  // Once something sits to the right of the direct block, its width is frozen.
  function freezeDirect(st) {
    if (!st.directCap) st.directCap = Math.max(1, Math.ceil(st.direct / L.DIRECT_ROWS));
  }

  function placeDirect(st) {
    var j = st.direct++;
    var c = gridCell(j, L.DIRECT_ROWS, st.directCap);
    return { x: L.DIRECT_X + c.col * L.SUB, y: alt(c.row) * L.ROW };
  }

  // Nested agents: their own block of sub-columns, each one in the free cell nearest its parent's row.
  function placeNested(st, id, parent, parentCol) {
    if (st.nestedX == null) { freezeDirect(st); st.nestedX = directRight(st) + L.NESTED_GAP; }
    var cap = st.nestedCap;
    var base = parentCol == null ? 0 : parentCol + 1;
    if (cap) base = Math.min(base, cap - 1);
    var row0 = Math.round(parent.y / L.ROW);
    for (var pass = 0; pass < 100000; pass++) {
      var cols = cap ? [] : [base + pass];
      if (cap) for (var c = base; c < cap; c++) cols.push(c);
      var k0 = cap ? pass * 12 : 0;
      for (var k = k0; k < k0 + 12; k++) {
        for (var ci = 0; ci < cols.length; ci++) {
          var key = cols[ci] + ':' + (row0 + alt(k));
          if (st.cells.has(key)) continue;
          st.cells.add(key);
          st.ncol.set(id, cols[ci]);
          if (cols[ci] > st.nestedMaxCol) st.nestedMaxCol = cols[ci];
          return { x: st.nestedX + cols[ci] * L.SUB, y: (row0 + alt(k)) * L.ROW };
        }
      }
    }
    return { x: st.nestedX, y: parent.y };
  }

  function anchorWorkflows(st) {
    if (st.wfX != null) return;
    freezeDirect(st);
    var right = directRight(st);
    if (st.nestedX != null) {
      st.nestedCap = Math.max(1, st.nestedMaxCol + 1);
      right = st.nestedX + (st.nestedCap - 1) * L.SUB;
    }
    st.wfX = right + L.WF_GAP;
  }

  function phaseIndex(wf, phase) {
    if (!wf || phase == null) return -1;
    return (wf.phases || []).indexOf(phase);
  }

  // A workflow's lane: phase columns sized from the agents known when it first appears (or total / phases).
  function ensureWorkflow(st, wf, agents) {
    var rec = st.wfs.get(wf.id);
    if (rec) return rec;
    anchorWorkflows(st);
    var phases = wf.phases || [];
    var nPh = Math.max(1, phases.length);
    var counts = phases.map(function () { return 0; }), extra = 0, known = 0;
    (agents || []).forEach(function (a) {
      if (a.workflowId !== wf.id) return;
      var i = phases.indexOf(a.phase);
      if (i >= 0) counts[i]++; else extra++;
      known++;
    });
    var total = Math.max(known, (wf.agentIds || []).length, wf.total || 0);
    var avg = Math.max(1, Math.ceil(total / nPh));
    if (!phases.length) counts = [];
    var cols = [], x = st.wfX, maxRows = 1;
    function column(n) {
      var rows = clamp(n, 1, L.PHASE_ROWS), sub = Math.max(1, Math.ceil(n / L.PHASE_ROWS));
      var c = { x: x, rows: rows, sub: sub };
      x += (sub - 1) * L.SUB + L.PHASE_GAP;
      if (rows > maxRows) maxRows = rows;
      return c;
    }
    counts.forEach(function (n) { cols.push(column(n || (known ? 1 : avg))); });
    var other = column(Math.max(1, extra));
    var head = (maxRows - 1) / 2 * L.ROW;
    // lanes stack top to bottom in order of first appearance; the first lane is centred on main's row
    if (st.lanesTop == null) st.lanesTop = -head - L.LANE_GAP / 2;
    var y = st.lanesTop + L.LANE_GAP / 2 + head;
    st.laneOrder.forEach(function (id) { y += laneHeight(st.wfs.get(id)); });
    rec = { y: y, cols: cols, other: other, maxRows: maxRows, counts: new Map(),
      head: head, bottom: head, ids: [] };
    st.wfs.set(wf.id, rec);
    st.laneOrder.push(wf.id);
    return rec;
  }

  // A lane's current height: from its heading band to its lowest dot, plus the gap.
  function laneHeight(rec) { return rec.head + rec.bottom + L.LANE_GAP; }

  // A lane that grew past its first size pushes the lanes after it down. Only whole lanes move
  // (every dot of a moved lane by the same amount); dots never move inside their lane.
  function restackLanes(st) {
    if (st.lanesTop == null) return;
    var top = st.lanesTop;
    st.laneOrder.forEach(function (id) {
      var rec = st.wfs.get(id);
      var y = top + L.LANE_GAP / 2 + rec.head;
      var d = y - rec.y;
      if (d) {
        rec.y = y;
        rec.ids.forEach(function (aid) { var p = st.pos.get(aid); st.pos.set(aid, { x: p.x, y: p.y + d }); });
      }
      top += laneHeight(rec);
    });
  }

  function columnOf(rec, i) { return i >= 0 && i < rec.cols.length ? rec.cols[i] : rec.other; }

  // Left and right edge and centre row of phase i (-1 = agents whose phase is not declared).
  function phaseSpan(st, wf, i) {
    var rec = st.wfs.get(wf.id);
    if (!rec) return { left: 0, right: 0, x: 0, y: 0, top: 0 };
    var c = columnOf(rec, i);
    var right = c.x + (c.sub - 1) * L.SUB;
    return { left: c.x, right: right, x: (c.x + right) / 2, y: rec.y, top: rec.y - (rec.maxRows - 1) / 2 * L.ROW };
  }

  function phaseCentre(st, wf, i) {
    var s = phaseSpan(st, wf, i);
    return { x: s.x, y: s.y };
  }

  function workflowCentre(st, wf) {
    var n = Math.max(1, (wf.phases || []).length);
    var a = phaseSpan(st, wf, 0), b = phaseSpan(st, wf, n - 1);
    return { x: (a.left + b.right) / 2, y: a.y };
  }

  function placeWorkflowAgent(st, wf, a) {
    var rec = st.wfs.get(wf.id);
    var idx = phaseIndex(wf, a.phase);
    if (idx < 0 && (wf.phases || []).length === 0) idx = -1;
    var j = rec.counts.get(idx) || 0;
    rec.counts.set(idx, j + 1);
    var c = columnOf(rec, idx);
    var cell = gridCell(j, c.rows, c.sub);
    var dy = (cell.row - (c.rows - 1) / 2) * L.ROW;
    if (dy > rec.bottom) rec.bottom = dy;
    rec.ids.push(a.id);
    return { x: c.x + cell.col * L.SUB, y: rec.y + dy };
  }

  function layoutGraph(graph, st) {
    st = st || newLayout();
    if (!graph) return st;
    if (st.session !== null && graph.session !== st.session) {
      var fresh = newLayout();
      for (var k in fresh) st[k] = fresh[k];
    }
    st.session = graph.session;
    var agents = graph.agents || [];
    var wfById = new Map();
    (graph.workflows || []).forEach(function (wf) { wfById.set(wf.id, wf); });
    var isWf = function (a) { return a.workflowId && wfById.has(a.workflowId) && a.id !== 'main' && a.kind !== 'main'; };
    // 1: main and direct agents (and nested ones whose parent is unknown or main)
    var nested = [];
    agents.forEach(function (a) {
      if (st.pos.has(a.id) || isWf(a)) return;
      if (a.id === 'main' || a.kind === 'main') { st.pos.set(a.id, { x: 0, y: 0 }); return; }
      if (a.kind === 'nested' && a.parentId && a.parentId !== 'main') { nested.push(a); return; }
      st.pos.set(a.id, placeDirect(st));
    });
    // 2: nested agents, parents first (a parent may itself be nested)
    var guard = 0;
    while (nested.length && guard++ < 64) {
      var rest = [];
      nested.forEach(function (a) {
        if (!st.pos.has(a.parentId)) { rest.push(a); return; }
        st.pos.set(a.id, placeNested(st, a.id, st.pos.get(a.parentId), st.ncol.has(a.parentId) ? st.ncol.get(a.parentId) : null));
      });
      if (rest.length === nested.length) break;
      nested = rest;
    }
    nested.forEach(function (a) { if (!st.pos.has(a.id)) st.pos.set(a.id, placeDirect(st)); });
    // 3: workflow lanes, then their agents
    (graph.workflows || []).forEach(function (wf) { ensureWorkflow(st, wf, agents); });
    agents.forEach(function (a) {
      if (st.pos.has(a.id) || !isWf(a)) return;
      st.pos.set(a.id, placeWorkflowAgent(st, wfById.get(a.workflowId), a));
    });
    restackLanes(st);
    return st;
  }

  // ---------------------------------------------------------------- pure: view (2D)
  function newCamera() { return { zoom: 1, baseZoom: 1, tx: 0, ty: 0 }; }

  // World point -> screen {x, y, s (scale)}.
  function project(p, cam, w, h) {
    return { x: w / 2 + (p.x - cam.tx) * cam.zoom, y: h / 2 + (p.y - cam.ty) * cam.zoom, s: cam.zoom };
  }

  // Screen point -> world point.
  function unproject(x, y, cam, w, h) {
    return { x: cam.tx + (x - w / 2) / cam.zoom, y: cam.ty + (y - h / 2) / cam.zoom };
  }

  // Zoom by f keeping the world point under screen (x, y) fixed.
  function zoomAt(cam, f, x, y, w, h, minZ, maxZ) {
    var before = unproject(x, y, cam, w, h);
    var out = Object.assign({}, cam);
    out.zoom = clamp(cam.zoom * f, minZ, maxZ);
    out.tx = before.x - (x - w / 2) / out.zoom;
    out.ty = before.y - (y - h / 2) / out.zoom;
    return out;
  }

  // Boxes: [{x, y, l, r, t, b}] = a world point with screen-pixel extents (dot radius, label width).
  // Returns the view with the largest zoom (<= maxZoom) that keeps every box inside the canvas,
  // minus opts.insets {top, right, bottom, left} (page overlays such as the map buttons).
  function fitView(boxes, w, h, opts) {
    opts = opts || {};
    var pad = opts.pad == null ? 14 : opts.pad;
    var minZ = opts.minZoom || 0.03, maxZ = opts.maxZoom || 2;
    var ins = opts.insets || {};
    var il = +ins.left || 0, ir = +ins.right || 0, it = +ins.top || 0, ib = +ins.bottom || 0;
    // never let overlays take more than half the canvas
    if (il + ir > w / 2) { il = ir = 0; }
    if (it + ib > h / 2) { it = ib = 0; }
    var cx = (il - ir) / 2, cy = (it - ib) / 2;
    w -= il + ir; h -= it + ib;
    if (!boxes.length || w <= 0 || h <= 0) return null;
    function span(z) {
      var x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      for (var i = 0; i < boxes.length; i++) {
        var b = boxes[i];
        var sx = b.x * z, sy = b.y * z;
        if (sx - b.l < x0) x0 = sx - b.l; if (sx + b.r > x1) x1 = sx + b.r;
        if (sy - b.t < y0) y0 = sy - b.t; if (sy + b.b > y1) y1 = sy + b.b;
      }
      return { x0: x0, x1: x1, y0: y0, y1: y1 };
    }
    function fits(z) { var s = span(z); return s.x1 - s.x0 <= w - 2 * pad && s.y1 - s.y0 <= h - 2 * pad; }
    var z = minZ;
    if (fits(maxZ)) z = maxZ;
    else if (fits(minZ)) {
      var lo = minZ, hi = maxZ;
      for (var i = 0; i < 40; i++) { var mid = (lo + hi) / 2; if (fits(mid)) lo = mid; else hi = mid; }
      z = lo;
    }
    var s = span(z);
    return { zoom: z, baseZoom: z, tx: ((s.x0 + s.x1) / 2 - cx) / z, ty: ((s.y0 + s.y1) / 2 - cy) / z };
  }

  // ---------------------------------------------------------------- pure: workflows and clusters
  function isClusterable(wf) { return (wf.agentIds || []).length >= CLUSTER_MIN; }

  function phaseStateOf(list) {
    if (!list.length) return 'future';
    var done = 0, waiting = 0;
    list.forEach(function (a) {
      if (a.status === 'done' || a.status === 'abandoned') done++;
      else if (a.status === 'waiting') waiting++;
    });
    if (done === list.length) return 'done';
    if (waiting === list.length) return 'future';
    return 'running';
  }

  function clusterSummary(wf, byId, ordinal) {
    var c = { done: 0, working: 0, quiet: 0, failed: 0, waiting: 0, abandoned: 0 };
    var phases = (wf.phases || []);
    var perPhase = phases.map(function () { return []; });
    (wf.agentIds || []).forEach(function (id) {
      var a = byId.get(id);
      if (!a) return;
      if (c[a.status] !== undefined) c[a.status]++;
      var i = phases.indexOf(a.phase);
      if (i >= 0) perPhase[i].push(a);
    });
    var done = wf.done != null ? wf.done : c.done;
    var total = wf.total != null ? wf.total : (wf.agentIds || []).length;
    var worst = c.failed ? '✕' + c.failed : c.quiet ? '!' + c.quiet : '';
    return {
      counts: c, done: done, total: total, worst: worst,
      attention: c.failed + c.quiet > 0,
      phaseStates: perPhase.map(phaseStateOf),
      label: 'wf ' + ordinal + ': ' + cutName(wf.name || wf.id) + ' ' + done + '/' + total
    };
  }

  // Expand a workflow: at most `max` open; a new one closes the oldest unless it needs attention.
  function expandList(list, id, needsAttention, max) {
    max = max || MAX_EXPANDED;
    var out = list.filter(function (x) { return x !== id; });
    out.push(id);
    while (out.length > max) {
      var drop = -1;
      for (var i = 0; i < out.length - 1; i++) {
        if (!needsAttention(out[i])) { drop = i; break; }
      }
      if (drop < 0) break;
      out.splice(drop, 1);
    }
    return out;
  }

  // ---------------------------------------------------------------- pure: scene
  // view: { expanded: [wfId], selection, dim: predicate|null }
  function buildScene(graph, st, view) {
    var items = [], byId = new Map(), wfById = new Map(), clusterOf = new Map(), clusters = new Map(), ordinal = new Map();
    if (!graph) return { items: items, byId: byId, wfById: wfById, clusterOf: clusterOf, clusters: clusters, ordinal: ordinal, anyExpanded: false };
    var expanded = new Set(view.expanded || []);
    (graph.agents || []).forEach(function (a) { byId.set(a.id, a); });
    var anyExpanded = false;
    (graph.workflows || []).forEach(function (wf, i) {
      wfById.set(wf.id, wf);
      ordinal.set(wf.id, i + 1);
      if (isClusterable(wf)) {
        if (expanded.has(wf.id)) anyExpanded = true;
        else {
          var item = { id: 'wf:' + wf.id, type: 'cluster', wf: wf, ordinal: i + 1,
            summary: clusterSummary(wf, byId, i + 1), pos: workflowCentre(st, wf) };
          clusters.set(wf.id, item);
          (wf.agentIds || []).forEach(function (id) { clusterOf.set(id, item.id); });
        }
      }
    });
    var pred = view.dim || null;
    (graph.agents || []).forEach(function (a) {
      if (clusterOf.has(a.id)) return;
      var p = st.pos.get(a.id);
      if (!p) return;
      var main = a.id === 'main';
      var dim = 1;
      if (anyExpanded && !main && !(a.workflowId && expanded.has(a.workflowId))) dim = 0.3;
      var match = false;
      if (pred) { match = !!safePred(pred, a); if (!match) dim = Math.min(dim, 0.15); }
      items.push({ id: a.id, type: 'star', agent: a, pos: p, main: main, status: a.status,
        family: a.family || 'unknown', dim: dim, match: match });
    });
    clusters.forEach(function (c) {
      var dim = anyExpanded ? 0.3 : 1;
      c.match = false;
      if (pred) {
        var any = (c.wf.agentIds || []).some(function (id) { var a = byId.get(id); return a && safePred(pred, a); });
        c.match = any;
        if (!any) dim = Math.min(dim, 0.15);
      }
      c.dim = dim;
      items.push(c);
    });
    return { items: items, byId: byId, wfById: wfById, clusterOf: clusterOf, clusters: clusters, ordinal: ordinal, anyExpanded: anyExpanded };
  }

  function safePred(pred, a) { try { return pred(a); } catch (e) { return true; } }

  // Which item id shows an agent (itself, or the cluster it is folded into).
  function visibleIdOf(scene, agentId) {
    if (scene.clusterOf.has(agentId)) return scene.clusterOf.get(agentId);
    return scene.byId.has(agentId) ? agentId : null;
  }

  // ---------------------------------------------------------------- pure: labels
  function labelPriority(item, selection) {
    if (item.type === 'cluster') {
      // a folded workflow ranks by its worst member, so a failed agent inside one is never unlabelled
      var c = item.summary.counts;
      return c.failed ? PRI.failed : c.quiet ? PRI.quiet : item.match ? PRI.match : c.working ? PRI.working : PRI.cluster;
    }
    var s = item.status;
    if (s === 'failed') return PRI.failed;
    if (s === 'quiet') return PRI.quiet;
    if (item.id === selection) return PRI.selected;
    if (item.match) return PRI.match;
    if (item.main) return PRI.main;
    if (s === 'working') return PRI.working;
    if (s === 'waiting') return PRI.waiting;
    return PRI.done;
  }

  function labelText(item) {
    if (item.type === 'cluster') {
      var sm = item.summary;
      return { name: sm.label, sub: sm.worst ? (sm.counts.failed ? sm.worst + ' failed' : sm.worst + ' quiet') : '' };
    }
    var a = item.agent, s = item.status;
    var name = cutName(a.name || (item.main ? 'Main session' : a.id));
    var sub;
    if (s === 'failed') sub = '✕ failed';
    else if (s === 'quiet') sub = '! quiet';
    else if (s === 'waiting') sub = 'waiting';
    else if (s === 'abandoned') sub = 'abandoned';
    else if (s === 'idle') sub = 'idle';
    else if (s === 'done') sub = 'done · ' + familyName(a);
    else sub = familyName(a);
    return { name: name, sub: sub };
  }

  // Summary label for a dense group: "6 quiet" (or "6 agents" for mixed statuses) at the head dot.
  function groupLabelText(item, group) {
    var n = group.hidden + 1;
    var word = group.status === 'idle' ? 'agents' : group.status || 'agents';
    var head = item.agent ? cutName(item.agent.name || item.id, 14) : '';
    return { name: n + ' ' + word, sub: head ? head + ' and ' + group.hidden + ' more' : '' };
  }

  // Estimated label width in px (11 px name, 10 px sub line), for overlap checks and fit.
  function labelWidth(t) { return Math.max(t.name.length * 6.4, t.sub.length * 5.6) + 10; }

  // cands: [{item, x, y}] on screen. Returns the ids that get a label: max 12 dots in priority
  // order (done only when zoomed >= 1.6x or selected) plus up to 6 cluster labels outside that budget.
  // The selected dot is placed first; after that a label overlapping one already placed is always
  // skipped and counted on it, so a dense group of one status shows one summary label ("6 quiet"). The counts are
  // on the non-enumerable `groups` property: { id: { hidden, status } }.
  function selectLabels(cands, opts) {
    var max = opts.max || MAX_LABELS;
    var zoomed = (opts.zoomFactor || 1) >= DONE_LABEL_ZOOM;
    var list = [];
    cands.forEach(function (c) {
      var it = c.item;
      var pri = labelPriority(it, opts.selection);
      var doneLike = it.type === 'star' && (it.status === 'done' || it.status === 'abandoned');
      if (doneLike && pri === PRI.done && !zoomed) return;
      if (it.dim <= 0.15 && pri > PRI.match) return;
      list.push({ c: c, pri: pri });
    });
    var first = function (x) { return x.c.item.id === opts.selection ? 0 : 1; };
    list.sort(function (a, b) {
      return first(a) - first(b) || a.pri - b.pri || (a.c.item.id < b.c.item.id ? -1 : a.c.item.id > b.c.item.id ? 1 : 0);
    });
    var out = [], boxes = [], stars = 0, clusters = 0, groups = {};
    for (var i = 0; i < list.length; i++) {
      var c = list[i].c;
      var isCluster = c.item.type === 'cluster';
      if (isCluster ? clusters >= MAX_CLUSTER_LABELS : stars >= max) continue;
      var t = labelText(c.item);
      // generous box: covers the per-status label offset (up to ~20 px) and font width differences
      var bw = labelWidth(t) + 26;
      // the main session is the left-most dot: its label goes on its left, clear of the direct column
      var box = { x: c.item.main ? c.x - 4 - bw : c.x + 4, y: c.y - 16, w: bw, h: t.sub ? 30 : 18 };
      var hit = null;
      for (var k = 0; k < boxes.length; k++) {
        var b = boxes[k];
        if (box.x < b.x + b.w && box.x + box.w > b.x && box.y < b.y + b.h && box.y + box.h > b.y) { hit = b; break; }
      }
      if (hit) {
        var gr = groups[hit.id];
        if (!isCluster && gr) {
          gr.hidden++;
          if (gr.status !== c.item.status) gr.status = null;
          // the summary text is longer than the head's own label: widen its box for later checks
          var gt = groupLabelText(gr.item, gr);
          hit.w = Math.max(hit.w, labelWidth(gt) + 26);
          hit.h = 30;
        }
        continue;
      }
      box.id = c.item.id;
      boxes.push(box);
      out.push(c.item.id);
      if (!isCluster) groups[c.item.id] = { hidden: 0, status: c.item.status, item: c.item };
      if (isCluster) clusters++; else stars++;
    }
    // a summary replaces the head's own label only for 3+ dots of one status ("6 quiet");
    // smaller or mixed groups keep the head's own label (a failed name is never summarised away)
    Object.keys(groups).forEach(function (id) {
      var gr = groups[id];
      if (gr.hidden < 2 || !gr.status) delete groups[id];
      else groups[id] = { hidden: gr.hidden, status: gr.status };
    });
    Object.defineProperty(out, 'groups', { value: groups, enumerable: false });
    return out;
  }

  // ---------------------------------------------------------------- pure: sizes and fit boxes
  function dotRadius(item, k) {
    if (item.type === 'cluster') return R.CLUSTER * k;
    return (item.main ? R.MAIN : R.DOT) * k;
  }
  function labelOffset(item, r) { return r + (item.type === 'star' && item.status === 'quiet' ? 11 : 5); }

  // Boxes for fitView: every visible dot, the label of every dot that can get one (not done), and the
  // workflow titles and phase headings of open workflows - so a fit never clips them at the edges.
  function sceneBoxes(scene, st, k) {
    k = k || 1;
    var out = [];
    scene.items.forEach(function (it) {
      var r = dotRadius(it, k) + 2;
      var box = { x: it.pos.x, y: it.pos.y, l: r, r: r, t: r, b: r };
      var doneLike = it.type === 'star' && !it.main && (it.status === 'done' || it.status === 'abandoned');
      if (!doneLike) {
        var t = labelText(it);
        if (it.main) box.l = Math.max(r, labelOffset(it, r - 2) + labelWidth(t));
        else box.r = Math.max(r, labelOffset(it, r - 2) + labelWidth(t));
        box.t = Math.max(r, 16);
        box.b = Math.max(r, t.sub ? 20 : 8);
      }
      out.push(box);
    });
    headings(scene, st).forEach(function (hd) {
      var half = hd.text.length * (hd.title ? 3.4 : 3.1) + 4;
      out.push({ x: hd.x, y: hd.y, l: hd.title ? 4 : half, r: hd.title ? half * 2 : half, t: hd.dy + 12, b: 0 });
    });
    return out;
  }

  // Headings over open workflows: { x, y (world, top dot row), dy (px above it), text, title, wfId }.
  function headings(scene, st) {
    var out = [];
    scene.wfById.forEach(function (wf) {
      if (scene.clusters.has(wf.id) || !st.wfs.has(wf.id)) return;
      var phases = wf.phases || [];
      var first = phaseSpan(st, wf, 0);
      out.push({ x: first.left, y: first.top, dy: L.TITLE, title: true, wfId: wf.id,
        text: 'wf ' + (scene.ordinal.get(wf.id) || '?') + ': ' + cutName(wf.name || wf.id) });
      phases.forEach(function (name, i) {
        var s = phaseSpan(st, wf, i);
        out.push({ x: s.x, y: s.top, dy: L.HEAD, title: false, wfId: wf.id, text: (i + 1) + ' ' + cutName(name, 18) });
      });
    });
    return out;
  }

  // ---------------------------------------------------------------- pure: edges
  // Returns world-space segments: { started: [[p, q]], handover: [[p, q]], message: [{p, q, label}] }.
  function selectEdges(graph, scene, st, opts) {
    var out = { started: [], handover: [], message: [] };
    if (!graph) return out;
    var sel = opts.selection || null;
    var posOf = function (agentId) {
      var vid = visibleIdOf(scene, agentId);
      if (!vid) return null;
      if (vid.indexOf('wf:') === 0) return scene.clusters.get(vid.slice(3)).pos;
      return st.pos.get(agentId) || null;
    };
    var seenWf = new Set();
    (graph.edges || []).forEach(function (e) {
      if (e.kind === 'started') {
        var child = scene.byId.get(e.to);
        if (!child || child.status === 'waiting') return;
        var from = posOf(e.from);
        if (!from) return;
        var wf = child.workflowId ? scene.wfById.get(child.workflowId) : null;
        if (wf && st.wfs.has(wf.id)) {
          var key = e.from + '>' + wf.id;
          if (seenWf.has(key)) return;
          seenWf.add(key);
          var s0 = phaseSpan(st, wf, 0);
          var anchor = scene.clusters.has(wf.id) ? scene.clusters.get(wf.id).pos : { x: s0.left - 14, y: s0.y };
          out.started.push([from, anchor]);
        } else {
          var to = posOf(e.to);
          if (to) out.started.push([from, to]);
        }
      } else if (e.kind === 'handover') {
        var a = String(e.from), b = String(e.to);
        var ia = a.lastIndexOf(':'), ib = b.lastIndexOf(':');
        if (ia < 0 || ib < 0) return;
        var w = scene.wfById.get(a.slice(0, ia));
        if (!w || scene.clusters.has(w.id) || !st.wfs.has(w.id)) return;
        var pa = phaseSpan(st, w, +a.slice(ia + 1)), pb = phaseSpan(st, w, +b.slice(ib + 1));
        out.handover.push([{ x: pa.right + 14, y: pa.y }, { x: pb.left - 14, y: pb.y }]);
      }
    });
    if (!sel) return out;
    var selPos = posOf(sel);
    if (!selPos || visibleIdOf(scene, sel) !== sel) return out;
    var perCluster = new Map();
    (graph.edges || []).forEach(function (e) {
      if (e.kind !== 'message' || (e.from !== sel && e.to !== sel)) return;
      var other = e.from === sel ? e.to : e.from;
      var vid = visibleIdOf(scene, other);
      if (!vid) return;
      var n = e.count || 1;
      if (vid.indexOf('wf:') === 0) {
        perCluster.set(vid, (perCluster.get(vid) || 0) + n);
        return;
      }
      var label;
      if (opts.presentation || !e.summary) label = n > 1 ? 'message ×' + n : 'message';
      else label = '“' + cutName(e.summary, 40) + '”' + (n > 1 ? ' ×' + n : '');
      out.message.push({ p: selPos, q: st.pos.get(other), label: label });
    });
    perCluster.forEach(function (n, vid) {
      out.message.push({ p: selPos, q: scene.clusters.get(vid.slice(3)).pos, label: '×' + n });
    });
    return out;
  }

  // ---------------------------------------------------------------- pure: animation gating
  function anyWorking(scene) {
    for (var i = 0; i < scene.items.length; i++) {
      var it = scene.items[i];
      if (it.type === 'star' && it.status === 'working') return true;
      if (it.type === 'cluster' && it.summary.counts.working > 0) return true;
    }
    return false;
  }

  function shouldAnimate(s) {
    return !!(s.working && s.visible && s.onScreen && !s.reducedMotion);
  }

  // ms between frames; 0 = draw on change only (data, view, pointer).
  function frameInterval(s) {
    if (!s.visible || !s.onScreen) return 0;
    return shouldAnimate(s) ? ANIM_MS : 0;
  }

  // One pending wake-up at most: a rAF for "draw now", or a timer then rAF for continuous frames.
  function createScheduler(env, onFrame) {
    var rafId = 0, timer = 0, interval = 0, stopped = false;
    function tick() {
      rafId = 0;
      if (stopped) return;
      onFrame();
      if (interval > 0 && !timer && !stopped) {
        timer = env.setTimeout(function () { timer = 0; if (!rafId && !stopped) rafId = env.raf(tick); }, interval);
      }
    }
    return {
      request: function () { if (!rafId && !stopped) rafId = env.raf(tick); },
      setInterval: function (ms) {
        var was = interval;
        interval = ms;
        if (ms > 0 && was === 0 && !rafId && !timer && !stopped) rafId = env.raf(tick);
        if (ms === 0 && timer) { env.clearTimeout(timer); timer = 0; }
      },
      interval: function () { return interval; },
      pending: function () { return !!(rafId || timer); },
      stop: function () {
        stopped = true;
        if (rafId) env.caf(rafId);
        if (timer) env.clearTimeout(timer);
        rafId = 0; timer = 0;
      }
    };
  }

  // ---------------------------------------------------------------- drawing: create
  function create(canvas, opts) {
    opts = opts || {};
    var env = opts.env || {};
    var win = env.window || root;
    var doc = env.document || canvas.ownerDocument || root.document;
    var E = {
      raf: env.raf || function (f) { return win.requestAnimationFrame(f); },
      caf: env.caf || function (id) { win.cancelAnimationFrame(id); },
      setTimeout: env.setTimeout || function (f, ms) { return win.setTimeout(f, ms); },
      clearTimeout: env.clearTimeout || function (id) { win.clearTimeout(id); },
      now: env.now || function () { return (win.performance || Date).now(); }
    };
    var IO = 'IntersectionObserver' in env ? env.IntersectionObserver : win.IntersectionObserver;
    var RO = 'ResizeObserver' in env ? env.ResizeObserver : win.ResizeObserver;
    var onSelect = typeof opts.onSelect === 'function' ? opts.onSelect : function () {};
    var onHover = typeof opts.onHover === 'function' ? opts.onHover : function () {};
    // optional: () => {top, right, bottom, left} in CSS px covered by page overlays; fits avoid them
    var insetsOf = typeof opts.insets === 'function' ? opts.insets : function () { return null; };
    function insets() { try { return insetsOf() || null; } catch (e) { return null; } }

    var ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var listeners = [];
    function on(target, type, fn, o) {
      if (!target || !target.addEventListener) return;
      var options = Object.assign({}, o || {});
      if (ac) options.signal = ac.signal;
      target.addEventListener(type, fn, options);
      listeners.push([target, type, fn, options]);
    }

    // layers: the given canvas = static layer; an overlay canvas = pulse rings only
    var ctx = canvas.getContext('2d');
    var anim = doc.createElement('canvas');
    anim.setAttribute('aria-hidden', 'true');
    var as = anim.style;
    if (as) { as.position = 'absolute'; as.pointerEvents = 'none'; }
    if (canvas.parentNode) canvas.parentNode.insertBefore(anim, canvas.nextSibling);
    var actx = anim.getContext('2d');
    if (canvas.tabIndex < 0 || canvas.tabIndex == null) canvas.tabIndex = 0;
    if (canvas.setAttribute && !canvas.getAttribute('aria-label')) {
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', 'Agent map. Drag to pan, scroll to zoom. Arrows pan, plus and minus zoom, F fits.');
    }

    var S = {
      graph: null, layout: newLayout(), scene: buildScene(null, null, {}), cam: newCamera(),
      expanded: [], selection: null, dim: null, reduced: false, presentation: false,
      w: 0, h: 0, dpr: 1, visible: true, onScreen: true, dragging: false,
      staticDirty: true, projected: [], pulsing: [], hover: null, fitted: false, userMoved: false,
      anyWork: false, destroyed: false,
      stats: { durations: [], stamps: [] }
    };
    S.visible = !doc || doc.visibilityState !== 'hidden';
    try {
      var mq = win.matchMedia && win.matchMedia('(prefers-reduced-motion: reduce)');
      if (mq) { S.reduced = !!mq.matches; on(mq, 'change', function (e) { setReduced(!!e.matches); }); }
    } catch (e) { /* no matchMedia */ }

    var sched = createScheduler(E, frame);

    function gate() {
      return { working: S.anyWork, visible: S.visible, onScreen: S.onScreen, reducedMotion: S.reduced };
    }
    function updateLoop() {
      if (S.destroyed) return;
      sched.setInterval(frameInterval(gate()));
    }
    function invalidate(staticToo) {
      if (staticToo !== false) S.staticDirty = true;
      if (S.destroyed || !S.visible || !S.onScreen) return;
      sched.request();
    }

    // ---- sizing
    function resize() {
      var cw = canvas.clientWidth || canvas.width || 0, ch = canvas.clientHeight || canvas.height || 0;
      var dpr = Math.min(DPR_CAP, win.devicePixelRatio || 1);
      if (cw === S.w && ch === S.h && dpr === S.dpr) return;
      S.w = cw; S.h = ch; S.dpr = dpr;
      canvas.width = Math.round(cw * dpr); canvas.height = Math.round(ch * dpr);
      anim.width = canvas.width; anim.height = canvas.height;
      if (as) {
        as.left = (canvas.offsetLeft || 0) + 'px'; as.top = (canvas.offsetTop || 0) + 'px';
        as.width = cw + 'px'; as.height = ch + 'px';
      }
      if (!S.userMoved && S.graph) doFit();
      invalidate();
    }
    var ro = null, io = null;
    if (RO) { ro = new RO(function () { resize(); }); ro.observe(canvas); }
    if (IO) {
      io = new IO(function (entries) {
        var e = entries[entries.length - 1];
        S.onScreen = !!(e && e.isIntersecting);
        updateLoop();
        if (S.onScreen) invalidate();
      });
      io.observe(canvas);
    }
    on(doc, 'visibilitychange', function () {
      S.visible = doc.visibilityState !== 'hidden';
      if (!S.visible) S.dragging = false;
      updateLoop();
      if (S.visible) invalidate();
    });
    resize();

    // ---- data
    function rebuild() {
      S.scene = buildScene(S.graph, S.layout, { expanded: S.expanded, selection: S.selection, dim: S.dim });
      S.anyWork = anyWorking(S.scene);
      updateLoop();
      invalidate();
    }

    function needsAttention(wfId) {
      var wf = S.scene.wfById.get(wfId);
      if (!wf) return false;
      return (wf.agentIds || []).some(function (id) {
        var a = S.scene.byId.get(id); return a && (a.status === 'failed' || a.status === 'quiet');
      });
    }

    function expand(wfId) {
      var wf = S.scene.wfById.get(wfId);
      if (!wf || !isClusterable(wf)) return;
      S.expanded = expandList(S.expanded, wfId, needsAttention);
      rebuild();
    }

    function zoomLimits() {
      var b = S.cam.baseZoom || 1;
      return { min: Math.max(0.02, b * 0.25), max: Math.min(10, Math.max(b * 12, 2)) };
    }

    function setView(v) {
      if (!v) return;
      S.cam = Object.assign({}, S.cam, v);
      invalidate();
    }

    function doFit() {
      if (!S.scene.items.length || !S.w || !S.h) return;
      var v = fitView(sceneBoxes(S.scene, S.layout, 1), S.w, S.h, { insets: insets() });
      if (!v) return;
      S.fitted = true;
      S.fitCount = S.scene.items.length;
      setView(v);
    }

    function focusOn(agentId) {
      var vid = visibleIdOf(S.scene, agentId);
      if (!vid) return;
      var it = null;
      for (var i = 0; i < S.scene.items.length; i++) if (S.scene.items[i].id === vid) { it = S.scene.items[i]; break; }
      if (!it) return;
      S.userMoved = true; // a deliberate view change: no auto-fit after it
      var lim = zoomLimits();
      setView({ tx: it.pos.x, ty: it.pos.y, zoom: clamp(Math.max(S.cam.zoom, S.cam.baseZoom * 1.5), lim.min, lim.max) });
    }

    // Fit the view to one open workflow (its dots, labels and headings).
    function focusWorkflow(wfId) {
      if (!S.w || !S.h) return;
      var wf = S.scene.wfById.get(wfId);
      if (!wf) return;
      var only = { items: [], wfById: new Map([[wfId, wf]]), clusters: S.scene.clusters, ordinal: S.scene.ordinal };
      S.scene.items.forEach(function (it) {
        if ((it.type === 'cluster' && it.wf.id === wfId) || (it.agent && it.agent.workflowId === wfId)) only.items.push(it);
      });
      if (!only.items.length) return;
      var v = fitView(sceneBoxes(only, S.layout, 1), S.w, S.h, { maxZoom: Math.max(S.cam.zoom, S.cam.baseZoom * 1.5), insets: insets() });
      if (!v) return;
      S.userMoved = true;
      setView({ tx: v.tx, ty: v.ty, zoom: v.zoom });
    }

    // ---- frame
    function frame() {
      if (S.destroyed) return;
      try { drawFrame(); } catch (err) {
        // one bad item must not stop the frame chain; the next change redraws
        S.staticDirty = false;
        if (root.console && root.console.error) root.console.error('agent map: frame failed', err);
      }
    }
    function drawFrame() {
      var t0 = E.now();
      var drewStatic = false;
      if (S.staticDirty) { drawStatic(); S.staticDirty = false; drewStatic = true; }
      var animating = shouldAnimate(gate());
      if (drewStatic || animating) drawAnim(animating ? t0 / 1000 : null);
      var t1 = E.now();
      var st = S.stats;
      st.durations.push(t1 - t0); if (st.durations.length > 120) st.durations.shift();
      st.stamps.push(t1);
      while (st.stamps.length && t1 - st.stamps[0] > 10000) st.stamps.shift();
    }

    function zoomFactor() { return S.cam.zoom / (S.cam.baseZoom || 1); }
    function sizeK() { return clamp(Math.sqrt(zoomFactor()), 0.85, 1.8); }

    var FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif';

    function drawStatic() {
      var g = ctx, w = S.w, h = S.h, dpr = S.dpr;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.globalAlpha = 1;
      g.fillStyle = BG; g.fillRect(0, 0, w, h);
      S.projected = []; S.pulsing = [];
      // empty states ("Pick a session" / "No agents in this session yet") are page text (WP-05)
      if (!S.graph || !(S.graph.agents || []).length) return;

      var cam = S.cam, k = sizeK(), animating = shouldAnimate(gate());
      var proj = [];
      S.scene.items.forEach(function (it) {
        var p = project(it.pos, cam, w, h);
        var r = dotRadius(it, k);
        if (p.x < -r - 4 || p.x > w + r + 4 || p.y < -r - 4 || p.y > h + r + 4) return; // off screen
        proj.push({ item: it, x: p.x, y: p.y, r: r, alpha: it.dim });
      });
      S.projected = proj;

      // edges, batched per style
      var edges = selectEdges(S.graph, S.scene, S.layout, { selection: S.selection, presentation: S.presentation });
      g.lineWidth = 1;
      var sa = clamp(2.4 / Math.sqrt(Math.max(1, edges.started.length)), 0.06, 0.28) * (S.scene.anyExpanded ? 0.6 : 1);
      strokeBatch(g, edges.started, 'rgba(148,163,184,' + sa.toFixed(3) + ')', null);
      strokeBatch(g, edges.handover, 'rgba(203,213,225,0.6)', [2, 4]);
      arrowHeads(g, edges.handover, 'rgba(203,213,225,0.7)');
      strokeBatch(g, edges.message.map(function (m) { return [m.p, m.q]; }), 'rgba(241,245,249,0.85)', [6, 4]);
      g.setLineDash([]);

      // workflow titles and phase headings over open workflows
      headings(S.scene, S.layout).forEach(function (hd) {
        var p = project(hd, cam, w, h);
        var faded = S.scene.anyExpanded && S.expanded.indexOf(hd.wfId) < 0;
        g.globalAlpha = faded ? 0.4 : 1;
        if (hd.title) {
          g.font = '600 11px ' + FONT; g.textAlign = 'left'; g.fillStyle = '#CBD5E1';
          g.fillText(hd.text, p.x - 4, p.y - hd.dy);
        } else {
          g.font = '600 10px ' + FONT; g.textAlign = 'center'; g.fillStyle = '#94A3B8';
          g.fillText(hd.text, p.x, p.y - hd.dy);
        }
      });
      g.globalAlpha = 1;
      g.textAlign = 'left';

      // dots, batched per colour and alpha
      var fills = new Map(), hollow = new Map(), crosses = [], marks = [], rings = [];
      proj.forEach(function (pr) {
        var it = pr.item;
        if (it.type === 'cluster') { drawCluster(g, pr); return; }
        var fam = hasOwn(FAMILY_COLOURS, it.family) ? it.family : 'unknown';
        var s = it.status, a = pr.alpha;
        if (s === 'waiting') { bucket(hollow, fam + '|' + a.toFixed(2), pr); return; }
        if (!it.main && (s === 'done' || s === 'abandoned' || s === 'idle')) a *= 0.55;
        bucket(fills, fam + '|' + a.toFixed(2), pr);
        if (s === 'failed') crosses.push(pr);
        else if (s === 'quiet') marks.push(pr);
        else if (s === 'working') { if (animating) S.pulsing.push(pr); else rings.push(pr); }
      });
      fills.forEach(function (list, key) {
        var parts = key.split('|');
        g.globalAlpha = +parts[1]; g.fillStyle = FAMILY_COLOURS[parts[0]];
        g.beginPath();
        list.forEach(function (pr) { g.moveTo(pr.x + pr.r, pr.y); g.arc(pr.x, pr.y, pr.r, 0, Math.PI * 2); });
        g.fill();
      });
      g.lineWidth = 1.2; g.setLineDash([2, 2]);
      hollow.forEach(function (list, key) {
        var parts = key.split('|');
        g.globalAlpha = +parts[1]; g.strokeStyle = FAMILY_COLOURS[parts[0]];
        g.beginPath();
        list.forEach(function (pr) { g.moveTo(pr.x + pr.r, pr.y); g.arc(pr.x, pr.y, pr.r, 0, Math.PI * 2); });
        g.stroke();
      });
      g.setLineDash([]);
      // working without the pulse (reduced motion, hidden): one steady thin ring
      rings.forEach(function (pr) {
        g.globalAlpha = 0.5 * pr.alpha; g.strokeStyle = FAMILY_COLOURS[hasOwn(FAMILY_COLOURS, pr.item.family) ? pr.item.family : 'unknown'];
        g.beginPath(); g.arc(pr.x, pr.y, pr.r + 3, 0, Math.PI * 2); g.stroke();
      });
      // failed: a cross over the dot (dark outline so it reads on every colour)
      crosses.forEach(function (pr) {
        var d = pr.r + 1.5;
        g.globalAlpha = pr.alpha;
        g.beginPath(); g.moveTo(pr.x - d, pr.y - d); g.lineTo(pr.x + d, pr.y + d); g.moveTo(pr.x + d, pr.y - d); g.lineTo(pr.x - d, pr.y + d);
        g.strokeStyle = BG; g.lineWidth = 3.4; g.stroke();
        g.strokeStyle = '#FFFFFF'; g.lineWidth = 1.6; g.stroke();
      });
      g.lineWidth = 1;
      // quiet: "!" next to the dot
      g.font = '700 11px ' + FONT; g.fillStyle = '#FFFFFF';
      marks.forEach(function (pr) { g.globalAlpha = pr.alpha; g.fillText('!', pr.x + pr.r + 2, pr.y + 4); });
      g.globalAlpha = 1;

      // selection ring
      var selVid = S.selection ? visibleIdOf(S.scene, S.selection) : null;
      proj.forEach(function (pr) {
        if (pr.item.id !== selVid) return;
        g.strokeStyle = '#FFFFFF'; g.lineWidth = 1.5;
        g.beginPath(); g.arc(pr.x, pr.y, pr.r + (pr.item.type === 'cluster' ? 6 : 4), 0, Math.PI * 2); g.stroke();
        g.lineWidth = 1;
      });

      // labels
      var picked = selectLabels(proj, { selection: S.selection, zoomFactor: zoomFactor() });
      var ids = new Set(picked);
      proj.forEach(function (pr) { if (ids.has(pr.item.id)) drawLabel(g, pr, picked.groups[pr.item.id]); });

      // message labels, near the selected dot; stacked when two meet
      g.font = '11px ' + FONT;
      var placed = [];
      edges.message.forEach(function (m) {
        var p = project(m.p, cam, w, h), q = project(m.q, cam, w, h);
        var lx = clamp(p.x + (q.x - p.x) * 0.3, 60, w - 60), ly = clamp(p.y + (q.y - p.y) * 0.3, 20, h - 10);
        for (var n = 0; n < 8 && placed.some(function (b) { return Math.abs(b.y - ly) < 17 && Math.abs(b.x - lx) < 160; }); n++) ly += 18;
        placed.push({ x: lx, y: ly });
        pill(g, m.label, lx, ly - 6, '#F1F5F9');
      });
    }

    function bucket(map, key, pr) {
      var l = map.get(key);
      if (!l) { l = []; map.set(key, l); }
      l.push(pr);
    }

    // overlay: the slow soft pulse ring around working dots (only while animating)
    function drawAnim(t) {
      var g = actx;
      g.setTransform(S.dpr, 0, 0, S.dpr, 0, 0);
      g.clearRect(0, 0, S.w, S.h);
      if (!S.graph || t == null || !S.pulsing.length) return;
      var ph = (t % PULSE_S) / PULSE_S;
      g.lineWidth = 1.5;
      var byAlpha = new Map();
      S.pulsing.forEach(function (pr) { bucket(byAlpha, (pr.alpha * 0.55 * (1 - ph)).toFixed(2), pr); });
      byAlpha.forEach(function (list, a) {
        g.globalAlpha = +a; g.strokeStyle = '#E2E8F0';
        g.beginPath();
        list.forEach(function (pr) { var r = pr.r + 2 + 7 * ph; g.moveTo(pr.x + r, pr.y); g.arc(pr.x, pr.y, r, 0, Math.PI * 2); });
        g.stroke();
      });
      g.globalAlpha = 1;
    }

    function strokeBatch(g, segs, style, dash) {
      if (!segs.length) return;
      g.globalAlpha = 1;
      g.strokeStyle = style;
      g.setLineDash(dash || []);
      g.beginPath();
      segs.forEach(function (s) {
        var p = project(s[0], S.cam, S.w, S.h), q = project(s[1], S.cam, S.w, S.h);
        g.moveTo(p.x, p.y); g.lineTo(q.x, q.y);
      });
      g.stroke();
    }

    function arrowHeads(g, segs, style) {
      if (!segs.length) return;
      g.setLineDash([]);
      g.fillStyle = style;
      g.beginPath();
      segs.forEach(function (s) {
        var p = project(s[0], S.cam, S.w, S.h), q = project(s[1], S.cam, S.w, S.h);
        var ang = Math.atan2(q.y - p.y, q.x - p.x), a = 6;
        g.moveTo(q.x, q.y);
        g.lineTo(q.x - a * Math.cos(ang - 0.45), q.y - a * Math.sin(ang - 0.45));
        g.lineTo(q.x - a * Math.cos(ang + 0.45), q.y - a * Math.sin(ang + 0.45));
        g.closePath();
      });
      g.fill();
    }

    // cluster: neutral grey ring, one segment per phase (done solid, running brighter, not started faint)
    function drawCluster(g, pr) {
      var sm = pr.item.summary, x = pr.x, y = pr.y, a = pr.alpha, r = pr.r;
      g.globalAlpha = a; g.fillStyle = '#94A3B8';
      g.beginPath(); g.arc(x, y, 3.5, 0, Math.PI * 2); g.fill();
      var n = Math.max(1, sm.phaseStates.length), seg = Math.PI * 2 / n, gap = Math.min(0.3, seg * 0.25);
      g.lineWidth = 3;
      for (var i = 0; i < n; i++) {
        var ps = sm.phaseStates[i] || 'future';
        g.globalAlpha = a * (ps === 'future' ? 0.25 : 1);
        g.strokeStyle = ps === 'running' ? '#FFFFFF' : '#94A3B8';
        var s0 = -Math.PI / 2 + i * seg + gap / 2;
        g.beginPath(); g.arc(x, y, r, s0, s0 + seg - gap); g.stroke();
      }
      g.lineWidth = 1;
      g.globalAlpha = 1;
    }

    function drawLabel(g, pr, group) {
      var t = group ? groupLabelText(pr.item, group) : labelText(pr.item);
      var selected = pr.item.id === S.selection || pr.item.id === 'wf:' + S.selection;
      var x = pr.x + labelOffset(pr.item, pr.r), y = pr.y - (t.sub ? 3 : -4);
      var a = clamp(Math.max(pr.alpha, 0.5), 0, 1);
      var nameFont = (selected ? '700 ' : '600 ') + '11px ' + FONT, subFont = '10px ' + FONT;
      g.font = nameFont;
      var wpx = g.measureText ? g.measureText(t.name).width : t.name.length * 6.4;
      g.font = subFont;
      var wsub = t.sub ? (g.measureText ? g.measureText(t.sub).width : t.sub.length * 5.6) : 0;
      var bw = Math.max(wpx, wsub) + 8, bh = t.sub ? 27 : 15;
      if (pr.item.main) x = pr.x - labelOffset(pr.item, pr.r) - bw + 4;
      g.globalAlpha = a * 0.78;
      g.fillStyle = BG;
      g.fillRect(x - 4, y - 11, bw, bh);
      g.globalAlpha = a;
      g.font = nameFont;
      g.fillStyle = '#F1F5F9';
      g.fillText(t.name, x, y);
      if (t.sub) {
        g.font = subFont;
        g.fillStyle = '#A3B1C6';
        g.fillText(t.sub, x, y + 12);
      }
      g.globalAlpha = 1;
    }

    function pill(g, text, x, y, colour) {
      var wpx = g.measureText ? g.measureText(text).width : text.length * 6;
      g.globalAlpha = 0.85; g.fillStyle = '#0B1122';
      g.fillRect(x - wpx / 2 - 5, y - 11, wpx + 10, 16);
      g.globalAlpha = 1; g.fillStyle = colour; g.textAlign = 'center';
      g.fillText(text, x, y);
      g.textAlign = 'left';
    }

    // ---- hit testing (linear scan of the dots on screen, nearest within radius)
    function hit(x, y) {
      var best = null, bestD = Infinity;
      for (var i = S.projected.length - 1; i >= 0; i--) {
        var pr = S.projected[i];
        var r = Math.max(9, pr.r + 4);
        var dx = pr.x - x, dy = pr.y - y, d = dx * dx + dy * dy;
        if (d <= r * r && d < bestD) { best = pr.item; bestD = d; }
      }
      return best;
    }

    // ---- input
    var pointers = new Map(), down = null, pinch = null;
    function localXY(e) {
      var r = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : { left: 0, top: 0 };
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }
    function pan(dx, dy) {
      S.userMoved = true;
      S.cam = Object.assign({}, S.cam, { tx: S.cam.tx - dx / S.cam.zoom, ty: S.cam.ty - dy / S.cam.zoom });
      invalidate();
    }
    function zoomBy(f, x, y) {
      var lim = zoomLimits();
      S.userMoved = true;
      S.cam = zoomAt(S.cam, f, x == null ? S.w / 2 : x, y == null ? S.h / 2 : y, S.w, S.h, lim.min, lim.max);
      invalidate();
    }

    on(canvas, 'pointerdown', function (e) {
      if (e.button != null && e.button !== 0) return; // primary button / touch / pen only
      var p = localXY(e);
      pointers.set(e.pointerId, p);
      if (canvas.setPointerCapture) try { canvas.setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
      if (pointers.size === 2) {
        var ps = Array.from(pointers.values());
        pinch = { d: Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y) || 1 };
        down = null;
        return;
      }
      down = { x: p.x, y: p.y, lx: p.x, ly: p.y, moved: false };
    });
    on(canvas, 'pointermove', function (e) {
      var p = localXY(e);
      if (pointers.has(e.pointerId)) pointers.set(e.pointerId, p);
      if (pinch && pointers.size === 2) {
        var ps = Array.from(pointers.values());
        var d = Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y) || 1;
        zoomBy(d / pinch.d, (ps[0].x + ps[1].x) / 2, (ps[0].y + ps[1].y) / 2); pinch.d = d;
        return;
      }
      if (down) {
        if (!down.moved && Math.hypot(p.x - down.x, p.y - down.y) < 4) return;
        if (!down.moved) { down.moved = true; S.dragging = true; }
        var dx = p.x - down.lx, dy = p.y - down.ly;
        down.lx = p.x; down.ly = p.y;
        pan(dx, dy);
        return;
      }
      var h = hit(p.x, p.y);
      var hid = h ? (h.type === 'cluster' ? null : h.id) : null;
      if (canvas.style) canvas.style.cursor = h ? 'pointer' : 'grab';
      if (hid !== S.hover) { S.hover = hid; onHover(hid); }
    });
    function endPointer(e) {
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      if (!down) return;
      var wasDrag = down.moved;
      down = null;
      S.dragging = false;
      if (wasDrag || e.type === 'pointercancel') return;
      var p = localXY(e), h = hit(p.x, p.y);
      if (!h) { if (S.selection !== null) { S.selection = null; onSelect(null); invalidate(); } return; }
      if (h.type === 'cluster') { expand(h.wf.id); focusWorkflow(h.wf.id); return; }
      S.selection = h.id;
      onSelect(h.id);
      invalidate();
    }
    on(canvas, 'pointerup', endPointer);
    on(canvas, 'pointercancel', endPointer);
    on(canvas, 'pointerleave', function () { if (S.hover !== null && !down) { S.hover = null; onHover(null); } });
    on(canvas, 'wheel', function (e) {
      if (e.preventDefault) e.preventDefault();
      var p = localXY(e);
      // trackpad pinch arrives as wheel + ctrlKey with small deltas: zoom faster for it
      var k = e.ctrlKey ? 0.01 : 0.0015;
      zoomBy(Math.exp(-clamp(e.deltaY, -200, 200) * k), p.x, p.y);
    }, { passive: false });
    on(canvas, 'keydown', function (e) {
      var k = e.key, step = 60;
      if (k === 'ArrowLeft') pan(step, 0);
      else if (k === 'ArrowRight') pan(-step, 0);
      else if (k === 'ArrowUp') pan(0, step);
      else if (k === 'ArrowDown') pan(0, -step);
      else if (k === '+' || k === '=') zoomBy(1.25);
      else if (k === '-' || k === '_') zoomBy(0.8);
      else if (k === 'f' || k === 'F') api.fit();
      else return;
      if (e.preventDefault) e.preventDefault();
    });

    function setReduced(b) {
      S.reduced = !!b;
      updateLoop();
      invalidate();
    }

    // ---- public API (WP-05 "Map interface")
    var api = {
      setGraph: function (graph) {
        if (S.destroyed) return;
        var newSession = !S.graph || !graph || graph.session !== (S.graph && S.graph.session);
        S.graph = graph || null;
        if (graph) layoutGraph(graph, S.layout); else S.layout = newLayout();
        if (newSession) { S.expanded = []; S.fitted = false; S.userMoved = false; S.cam = newCamera(); }
        rebuild();
        // fit on the first graph with dots to show (and on a new session); later updates never move
        // the view, except until the user has touched it while the first view has under 2 dots
        if (graph && !S.userMoved && (!S.fitted || S.fitCount < 2)) doFit();
      },
      setSelection: function (id) {
        if (S.destroyed) return;
        id = id || null;
        if (id === S.selection) return; // e.g. the page echoing back our own onSelect
        S.selection = id;
        if (id && S.scene.byId.has(id)) {
          var a = S.scene.byId.get(id);
          if (a.workflowId && S.scene.clusters.has(a.workflowId)) expand(a.workflowId);
          focusOn(id);
        }
        invalidate();
      },
      setDim: function (pred) { S.dim = typeof pred === 'function' ? pred : null; rebuild(); },
      setReducedMotion: setReduced,
      setPresentation: function (b) { S.presentation = !!b; invalidate(); },
      fit: function () { S.userMoved = true; doFit(); },
      collapseAll: function () { S.expanded = []; rebuild(); doFit(); },
      zoomIn: function () { zoomBy(1.25); },
      zoomOut: function () { zoomBy(0.8); },
      reset: function () { S.userMoved = true; doFit(); },
      expand: function (wfId) { expand(wfId); focusWorkflow(wfId); },
      destroy: function () {
        if (S.destroyed) return;
        S.destroyed = true;
        sched.stop();
        if (ac) ac.abort();
        listeners.forEach(function (l) { if (l[0].removeEventListener) l[0].removeEventListener(l[1], l[2], l[3]); });
        listeners = [];
        if (ro) ro.disconnect();
        if (io) io.disconnect();
        if (anim.parentNode) anim.parentNode.removeChild(anim);
        S.graph = null; S.projected = []; S.pulsing = []; S.scene = buildScene(null, null, {});
      },
      // dev only: perf counter for the demo page
      _stats: function () {
        var d = S.stats.durations, sum = 0;
        for (var i = 0; i < d.length; i++) sum += d[i];
        return { avgFrameMs: d.length ? sum / d.length : 0, framesLast10s: S.stats.stamps.length,
          interval: sched.interval(), pending: sched.pending(), listeners: listeners.length };
      },
      _redrawNow: function () { S.staticDirty = true; frame(); },
      _camera: function (patch) { if (patch) { S.cam = Object.assign({}, S.cam, patch); S.staticDirty = true; } return Object.assign({}, S.cam); }
    };
    return api;
  }

  var AgentMap = {
    create: create,
    pure: {
      FAMILY_COLOURS: FAMILY_COLOURS, PRI: PRI, L: L, cutName: cutName, alt: alt, gridCell: gridCell,
      newLayout: newLayout, layoutGraph: layoutGraph, phaseCentre: phaseCentre, phaseSpan: phaseSpan,
      workflowCentre: workflowCentre, newCamera: newCamera, project: project, unproject: unproject,
      zoomAt: zoomAt, fitView: fitView, sceneBoxes: sceneBoxes, headings: headings,
      clusterSummary: clusterSummary, isClusterable: isClusterable, expandList: expandList,
      buildScene: buildScene, visibleIdOf: visibleIdOf, labelPriority: labelPriority, labelText: labelText,
      selectLabels: selectLabels, groupLabelText: groupLabelText, selectEdges: selectEdges, anyWorking: anyWorking,
      shouldAnimate: shouldAnimate, frameInterval: frameInterval, createScheduler: createScheduler
    }
  };
  root.AgentMap = AgentMap;
})(typeof globalThis !== 'undefined' ? globalThis : this);
