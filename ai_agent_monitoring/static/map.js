/* AI Agent Monitoring - star map (WP-06, spec 4.4).
 *
 * Classic script (no ES module): sets globalThis.AgentMap. No dependencies, Canvas2D only.
 *
 *   const map = AgentMap.create(canvas, { onSelect(id|null), onHover(id|null) })
 *   map.setGraph(graph); map.setSelection(id|null); map.setDim(pred|null)
 *   map.setReducedMotion(bool); map.setPresentation(bool)
 *   map.fit(); map.collapseAll(); map.destroy()
 *   extras for the page buttons: map.zoomIn(); map.zoomOut(); map.reset();
 *   map.toggleOrbit() -> bool; map.expand(workflowId)
 *   optional create option onOrbitChange(isOrbiting): orbit turned on/off (button, Space, 60 s idle stop)
 *
 * The pure functions (layout, projection, scene, labels, edges, clusters, gating) are in
 * AgentMap.pure so `node --test tests/js/map.*.test.mjs` can cover them without a browser.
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
  var MAX_TWINKLE = 20;
  var NAME_MAX = 22;
  var DONE_LABEL_ZOOM = 1.6;
  var ANIM_MS = 100;             // 10 fps while something is working
  var INTERACTIVE_MS = 1000 / 15; // drag / orbit
  var FLIGHT_MS = 1000 / 30;
  var FLIGHT_TIME = 600;
  var ORBIT_IDLE_STOP = 60000;
  var ORBIT_SPEED = 0.12;        // rad per second
  var DPR_CAP = 1.5;
  var PITCH0 = -15 * Math.PI / 180;
  var FOCAL = 1600;

  var L = { MAIN_X: -150, DIRECT_X: 60, WF_X: 340, COL: 150, LANE_GAP: 90,
    DIRECT_SPACING: 10, PHASE_SPACING: 8, CHILD_SPACING: 7, CHILD_DX: 80,
    DIRECT_WIDTH: 70, PHASE_WIDTH: 46 };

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

  // Golden-angle disc: index j -> offsets (a, b) with j = 0 at the centre.
  function sunflower(j, spacing) {
    var r = spacing * Math.sqrt(j);
    var t = j * 2.399963229728653;
    return { a: r * Math.cos(t), b: r * Math.sin(t) };
  }
  // Well-spread value in [-0.5, 0.5) for index j (golden ratio sequence) - gives columns thickness.
  function spread(j) { return ((j * 0.6180339887498949) % 1) - 0.5; }
  function discRadius(n, spacing) { return spacing * Math.sqrt(Math.max(1, n)); }

  // ---------------------------------------------------------------- pure: layout
  // Deterministic and append-only: a position, once given to an agent id, never changes.
  function newLayout() {
    return { session: null, pos: new Map(), direct: 0, children: new Map(), wfs: new Map(),
      laneTop: 0, laneBottom: 0, lanes: 0 };
  }

  function ensureWorkflow(st, wf) {
    var rec = st.wfs.get(wf.id);
    if (rec) return rec;
    var nPh = Math.max(1, (wf.phases || []).length);
    var perPhase = Math.max(8, Math.ceil(((wf.agentIds || []).length || wf.total || 0) / nPh));
    var h = 2 * discRadius(perPhase, L.PHASE_SPACING) + L.LANE_GAP;
    var y;
    if (st.lanes === 0) { y = 0; st.laneTop = -h / 2; st.laneBottom = h / 2; }
    else if (st.lanes % 2 === 1) { y = st.laneBottom + h / 2; st.laneBottom += h; }
    else { y = st.laneTop - h / 2; st.laneTop -= h; }
    st.lanes++;
    rec = { y: y, counts: new Map() };
    st.wfs.set(wf.id, rec);
    return rec;
  }

  function phaseIndex(wf, phase) {
    if (!wf || phase == null) return -1;
    return (wf.phases || []).indexOf(phase);
  }

  // Column centre of phase i (-1 = agents whose phase is not in the declared list).
  function phaseCentre(st, wf, i) {
    var rec = st.wfs.get(wf.id);
    var y = rec ? rec.y : 0;
    return { x: L.WF_X + (i < 0 ? -0.6 : i) * L.COL, y: y, z: 0 };
  }

  function workflowCentre(st, wf) {
    var n = Math.max(1, (wf.phases || []).length);
    var c = phaseCentre(st, wf, 0);
    c.x += (n - 1) / 2 * L.COL;
    return c;
  }

  function layoutGraph(graph, st) {
    st = st || newLayout();
    if (!graph) return st;
    if (st.session !== null && graph.session !== st.session) {
      var fresh = newLayout();
      for (var k in fresh) st[k] = fresh[k];
    }
    st.session = graph.session;
    var wfById = new Map();
    (graph.workflows || []).forEach(function (wf) { wfById.set(wf.id, wf); ensureWorkflow(st, wf); });
    (graph.agents || []).forEach(function (a) {
      if (st.pos.has(a.id)) return;
      var p, j, o;
      var wf = a.workflowId ? wfById.get(a.workflowId) : null;
      if (a.id === 'main' || a.kind === 'main') {
        p = { x: L.MAIN_X, y: 0, z: 0 };
      } else if (wf) {
        var rec = st.wfs.get(wf.id);
        var idx = phaseIndex(wf, a.phase);
        j = rec.counts.get(idx) || 0;
        rec.counts.set(idx, j + 1);
        o = sunflower(j, L.PHASE_SPACING);
        var c = phaseCentre(st, wf, idx);
        p = { x: c.x + spread(j) * L.PHASE_WIDTH, y: c.y + o.a, z: o.b };
      } else if (a.kind === 'nested' && a.parentId && st.pos.has(a.parentId) && a.parentId !== 'main') {
        var pp = st.pos.get(a.parentId);
        j = st.children.get(a.parentId) || 0;
        st.children.set(a.parentId, j + 1);
        o = sunflower(j + 1, L.CHILD_SPACING);
        p = { x: pp.x + L.CHILD_DX + spread(j) * 20, y: pp.y + o.a, z: pp.z + o.b };
      } else {
        j = st.direct++;
        o = sunflower(j, L.DIRECT_SPACING);
        p = { x: L.DIRECT_X + spread(j) * L.DIRECT_WIDTH, y: o.a, z: o.b };
      }
      st.pos.set(a.id, p);
    });
    return st;
  }

  // ---------------------------------------------------------------- pure: camera
  function newCamera() {
    return { yaw: 0, pitch: PITCH0, zoom: 1, baseZoom: 1, tx: 0, ty: 0, tz: 0 };
  }

  // World point -> screen {x, y, s (scale), z (depth, + = further away)}; null when behind the camera.
  function project(p, cam, w, h) {
    var x = p.x - cam.tx, y = p.y - cam.ty, z = p.z - cam.tz;
    var cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw), cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
    var x1 = x * cy - z * sy, z1 = x * sy + z * cy;
    var y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;
    var d = FOCAL + z2 * cam.zoom;
    if (d < 80) return null;
    var s = FOCAL / d * cam.zoom;
    return { x: w / 2 + x1 * s, y: h / 2 + y2 * s, s: s, z: z2 };
  }

  // Camera that shows every point with a margin; keeps yaw and pitch.
  function fitCamera(points, cam, w, h) {
    var out = Object.assign({}, cam);
    if (!points.length || w <= 0 || h <= 0) return out;
    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity, minZ = Infinity, maxZ = -Infinity;
    points.forEach(function (p) {
      if (p.x < minX) minX = p.x; if (p.x > maxX) maxX = p.x;
      if (p.y < minY) minY = p.y; if (p.y > maxY) maxY = p.y;
      if (p.z < minZ) minZ = p.z; if (p.z > maxZ) maxZ = p.z;
    });
    out.tx = (minX + maxX) / 2; out.ty = (minY + maxY) / 2; out.tz = (minZ + maxZ) / 2;
    out.zoom = 1;
    var ex = 1, ey = 1;
    points.forEach(function (p) {
      var q = project(p, out, 0, 0);
      if (!q) return;
      ex = Math.max(ex, Math.abs(q.x)); ey = Math.max(ey, Math.abs(q.y));
    });
    var zx = (w / 2 - Math.min(140, w * 0.16)) / ex, zy = (h / 2 - Math.min(60, h * 0.1)) / ey;
    out.zoom = clamp(Math.min(zx, zy), 0.05, 4);
    out.baseZoom = out.zoom;
    return out;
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
    var items = [], byId = new Map(), wfById = new Map(), clusterOf = new Map(), clusters = new Map();
    if (!graph) return { items: items, byId: byId, wfById: wfById, clusterOf: clusterOf, clusters: clusters, anyExpanded: false };
    var expanded = new Set(view.expanded || []);
    (graph.agents || []).forEach(function (a) { byId.set(a.id, a); });
    var anyExpanded = false;
    (graph.workflows || []).forEach(function (wf, i) {
      wfById.set(wf.id, wf);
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
    return { items: items, byId: byId, wfById: wfById, clusterOf: clusterOf, clusters: clusters, anyExpanded: anyExpanded };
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

  function labelText(item, presentation) {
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

  // Summary label for a dense group: "6 quiet" (or "6 agents" for mixed statuses) at the head star.
  function groupLabelText(item, group) {
    var n = group.hidden + 1;
    var word = group.status === 'idle' ? 'agents' : group.status || 'agents';
    var head = item.agent ? cutName(item.agent.name || item.id, 14) : '';
    return { name: n + ' ' + word, sub: head ? head + ' and ' + group.hidden + ' more' : '' };
  }

  // cands: [{item, x, y, z}] on screen. Returns the ids that get a label: max 12 stars in priority
  // order (done only when zoomed >= 1.6x or selected) plus up to 6 cluster labels outside that budget.
  // The selected star is placed first; after that a label overlapping one already placed is always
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
      return first(a) - first(b) || a.pri - b.pri || a.c.z - b.c.z || (a.c.item.id < b.c.item.id ? -1 : a.c.item.id > b.c.item.id ? 1 : 0);
    });
    var out = [], boxes = [], stars = 0, clusters = 0, groups = {};
    for (var i = 0; i < list.length; i++) {
      var c = list[i].c;
      var isCluster = c.item.type === 'cluster';
      if (isCluster ? clusters >= MAX_CLUSTER_LABELS : stars >= max) continue;
      var t = labelText(c.item);
      var wpx = Math.max(t.name.length * 6.4, t.sub.length * 5.6) + 10;
      // generous box: covers the per-status label offset (up to ~20 px) and font width differences
      var box = { x: c.x + 4, y: c.y - 16, w: wpx + 26, h: t.sub ? 30 : 18 };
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
          hit.w = Math.max(hit.w, Math.max(gt.name.length * 6.4, gt.sub.length * 5.6) + 36);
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
    // a summary replaces the head's own label only for 3+ stars of one status ("6 quiet");
    // smaller or mixed groups keep the head's own label (a failed name is never summarised away)
    Object.keys(groups).forEach(function (id) {
      var gr = groups[id];
      if (gr.hidden < 2 || !gr.status) delete groups[id];
      else groups[id] = { hidden: gr.hidden, status: gr.status };
    });
    Object.defineProperty(out, 'groups', { value: groups, enumerable: false });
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
        if (wf) {
          var key = e.from + '>' + wf.id;
          if (seenWf.has(key)) return;
          seenWf.add(key);
          var anchor = scene.clusters.has(wf.id) ? scene.clusters.get(wf.id).pos : phaseCentre(st, wf, 0);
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
        if (!w || scene.clusters.has(w.id)) return;
        out.handover.push([phaseCentre(st, w, +a.slice(ia + 1)), phaseCentre(st, w, +b.slice(ib + 1))]);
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

  // ms between frames; 0 = draw on change only.
  function frameInterval(s) {
    if (!s.visible || !s.onScreen) return 0;
    if (s.flying) return FLIGHT_MS;
    if (s.dragging || s.orbiting) return INTERACTIVE_MS;
    if (shouldAnimate(s)) return ANIM_MS;
    return 0;
  }

  // First 20 working stars (stable item order) twinkle.
  function pickTwinklers(items, max) {
    max = max == null ? MAX_TWINKLE : max;
    var out = new Set();
    for (var i = 0; i < items.length && out.size < max; i++) {
      if (items[i].type === 'star' && items[i].status === 'working') out.add(items[i].id);
    }
    return out;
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

  // ---------------------------------------------------------------- drawing: sprites
  function makeCanvas(doc, w, h) {
    var c = doc.createElement('canvas');
    c.width = w; c.height = h;
    return c;
  }

  function hexA(hex, a) {
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + a + ')';
  }

  function makeSprites(doc) {
    var S = { halo: {}, haloSoft: {}, core: null, rayH: null, rayV: null, clusterHalo: null };
    var R = 64;
    function halo(colour, strength) {
      var c = makeCanvas(doc, R * 2, R * 2), g = c.getContext('2d');
      var gr = g.createRadialGradient(R, R, 0, R, R, R);
      gr.addColorStop(0, 'rgba(255,255,255,' + (0.85 * strength) + ')');
      gr.addColorStop(0.1, hexA(colour, 0.75 * strength));
      gr.addColorStop(0.3, hexA(colour, 0.26 * strength));
      gr.addColorStop(0.6, hexA(colour, 0.07 * strength));
      gr.addColorStop(1, hexA(colour, 0));
      g.fillStyle = gr; g.fillRect(0, 0, R * 2, R * 2);
      return c;
    }
    Object.keys(FAMILY_COLOURS).forEach(function (f) {
      S.halo[f] = halo(FAMILY_COLOURS[f], 1);
      S.haloSoft[f] = halo(FAMILY_COLOURS[f], 0.55);
    });
    S.clusterHalo = halo('#CBD5E1', 0.9);
    var core = makeCanvas(doc, 32, 32), cg = core.getContext('2d');
    var cr = cg.createRadialGradient(16, 16, 0, 16, 16, 16);
    cr.addColorStop(0, 'rgba(255,255,255,1)'); cr.addColorStop(0.45, 'rgba(255,255,255,1)');
    cr.addColorStop(0.7, 'rgba(255,255,255,0.35)'); cr.addColorStop(1, 'rgba(255,255,255,0)');
    cg.fillStyle = cr; cg.fillRect(0, 0, 32, 32);
    S.core = core;
    function ray(horizontal) {
      var len = 128, th = 7;
      var c = makeCanvas(doc, horizontal ? len : th, horizontal ? th : len), g = c.getContext('2d');
      var gr = horizontal ? g.createLinearGradient(0, 0, len, 0) : g.createLinearGradient(0, 0, 0, len);
      gr.addColorStop(0, 'rgba(255,255,255,0)'); gr.addColorStop(0.42, 'rgba(255,255,255,0.55)');
      gr.addColorStop(0.5, 'rgba(255,255,255,1)'); gr.addColorStop(0.58, 'rgba(255,255,255,0.55)');
      gr.addColorStop(1, 'rgba(255,255,255,0)');
      g.fillStyle = gr;
      if (horizontal) { g.globalAlpha = 0.25; g.fillRect(0, 1, len, 5); g.globalAlpha = 1; g.fillRect(0, 3, len, 1); }
      else { g.globalAlpha = 0.25; g.fillRect(1, 0, 5, len); g.globalAlpha = 1; g.fillRect(3, 0, 1, len); }
      return c;
    }
    S.rayH = ray(true); S.rayV = ray(false);
    return S;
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
    var onOrbitChange = typeof opts.onOrbitChange === 'function' ? opts.onOrbitChange : function () {};
    // every orbit on/off goes through here, so the page's Orbit button stays in sync
    function setOrbit(b) {
      b = !!b;
      if (S.orbiting === b) return;
      S.orbiting = b;
      try { onOrbitChange(b); } catch (e) { /* the page's handler must not break the map */ }
    }

    var ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var listeners = [];
    function on(target, type, fn, o) {
      if (!target || !target.addEventListener) return;
      var options = Object.assign({}, o || {});
      if (ac) options.signal = ac.signal;
      target.addEventListener(type, fn, options);
      listeners.push([target, type, fn, options]);
    }

    // layers: the given canvas = static layer; an overlay canvas = animation layer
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
      canvas.setAttribute('aria-label', 'Agent map. Drag to rotate, Shift and drag to pan, scroll to zoom. Arrows rotate, plus and minus zoom, F fits, R resets, Space orbits.');
    }
    var sprites = makeSprites(doc);

    var S = {
      graph: null, layout: newLayout(), scene: buildScene(null, null, {}), cam: newCamera(),
      expanded: [], selection: null, dim: null, reduced: false, presentation: false,
      w: 0, h: 0, dpr: 1, visible: true, onScreen: true, dragging: false, orbiting: false,
      flight: null, lastInput: 0, staticDirty: true, projected: [], hover: null, fitted: false,
      twinklers: new Set(), anyWork: false, destroyed: false,
      stats: { durations: [], stamps: [] }
    };
    S.visible = !doc || doc.visibilityState !== 'hidden';
    try {
      var mq = win.matchMedia && win.matchMedia('(prefers-reduced-motion: reduce)');
      if (mq) { S.reduced = !!mq.matches; on(mq, 'change', function (e) { setReduced(!!e.matches); }); }
    } catch (e) { /* no matchMedia */ }

    var sched = createScheduler(E, frame);

    function gate() {
      return { working: S.anyWork, visible: S.visible, onScreen: S.onScreen, reducedMotion: S.reduced,
        dragging: S.dragging, orbiting: S.orbiting, flying: !!S.flight };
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
      if (!S.userMoved && S.graph) doFit(false);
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
      if (!S.visible) { S.dragging = false; }
      updateLoop();
      if (S.visible) invalidate();
    });
    resize();

    // ---- data
    function rebuild() {
      S.scene = buildScene(S.graph, S.layout, { expanded: S.expanded, selection: S.selection, dim: S.dim });
      S.anyWork = anyWorking(S.scene);
      S.twinklers = pickTwinklers(S.scene.items);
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

    function visiblePoints() {
      return S.scene.items.map(function (it) { return it.pos; });
    }

    function doFit(animate) {
      var pts = visiblePoints();
      if (!pts.length || !S.w || !S.h) return;
      var target = fitCamera(pts, S.cam, S.w, S.h);
      S.fitted = true;
      S.fitCount = pts.length;
      flyTo(target, animate);
    }

    function flyTo(target, animate) {
      if (!animate || S.reduced || !S.visible) {
        S.cam = Object.assign({}, S.cam, target);
        S.flight = null;
        updateLoop();
        invalidate();
        return;
      }
      S.flight = { from: Object.assign({}, S.cam), to: Object.assign({}, S.cam, target), t0: E.now() };
      updateLoop();
      invalidate();
    }

    function focusOn(agentId) {
      var vid = visibleIdOf(S.scene, agentId);
      if (!vid) return;
      var it = null;
      for (var i = 0; i < S.scene.items.length; i++) if (S.scene.items[i].id === vid) { it = S.scene.items[i]; break; }
      if (!it) return;
      S.userMoved = true; // a deliberate camera move: no auto-fit after it
      var zoom = Math.max(S.cam.zoom, S.cam.baseZoom * 1.8);
      flyTo({ tx: it.pos.x, ty: it.pos.y, tz: it.pos.z, zoom: zoom }, true);
    }

    // ---- frame
    function frame() {
      if (S.destroyed) return;
      try { drawFrame(); } catch (err) {
        // one bad item must not stop the frame chain; the next change redraws
        S.staticDirty = false; S.flight = null;
        if (root.console && root.console.error) root.console.error('agent map: frame failed', err);
      }
    }
    function drawFrame() {
      var t0 = E.now();
      if (S.flight) {
        var k = clamp((t0 - S.flight.t0) / FLIGHT_TIME, 0, 1);
        var e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        var f = S.flight.from, to = S.flight.to;
        ['tx', 'ty', 'tz', 'zoom', 'yaw', 'pitch'].forEach(function (key) { S.cam[key] = f[key] + (to[key] - f[key]) * e; });
        S.cam.baseZoom = to.baseZoom;
        S.staticDirty = true;
        if (k >= 1) { S.flight = null; updateLoop(); }
      }
      if (S.orbiting) {
        if (t0 - S.lastInput > ORBIT_IDLE_STOP || S.reduced) { setOrbit(false); updateLoop(); }
        else {
          var dt = S.lastOrbit ? Math.min(0.2, (t0 - S.lastOrbit) / 1000) : 0;
          S.cam.yaw += ORBIT_SPEED * dt;
          S.staticDirty = true;
        }
        S.lastOrbit = t0;
      } else S.lastOrbit = 0;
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

    function isAnimated(it) {
      if (it.type === 'cluster') return it.summary.counts.working > 0 || it.summary.phaseStates.indexOf('running') >= 0;
      return it.status === 'working' || it.status === 'quiet';
    }

    function zoomFactor() { return S.cam.zoom / (S.cam.baseZoom || 1); }

    function drawStatic() {
      var g = ctx, w = S.w, h = S.h, dpr = S.dpr;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, w, h);
      var bg = g.createRadialGradient(w * 0.45, h * 0.42, 0, w * 0.45, h * 0.42, Math.max(w, h) * 0.75);
      bg.addColorStop(0, '#0C1431'); bg.addColorStop(0.7, '#070B16');
      g.fillStyle = bg; g.fillRect(0, 0, w, h);
      // empty states ("Pick a session" / "No agents in this session yet") are page text (WP-05)
      if (!S.graph || !(S.graph.agents || []).length) { S.projected = []; return; }

      var zf = zoomFactor(), sizeScale = clamp(Math.sqrt(zf), 0.7, 2.4);
      var proj = [];
      S.scene.items.forEach(function (it) {
        var p = project(it.pos, S.cam, w, h);
        if (!p) return;
        var depth = clamp(0.8 - p.z * S.cam.zoom / 900, 0.45, 1);
        proj.push({ item: it, x: p.x, y: p.y, z: p.z, size: clamp(p.s / S.cam.zoom, 0.6, 1.6) * sizeScale, alpha: depth * it.dim });
      });
      proj.sort(function (a, b) { return b.z - a.z; });
      S.projected = proj;

      // edges, batched per style
      var edges = selectEdges(S.graph, S.scene, S.layout, { selection: S.selection, presentation: S.presentation });
      g.lineWidth = 1;
      var sa = clamp(2.2 / Math.sqrt(Math.max(1, edges.started.length)), 0.05, 0.2) * (S.scene.anyExpanded ? 0.6 : 1);
      strokeBatch(g, edges.started, 'rgba(148,163,184,' + sa.toFixed(3) + ')', null);
      strokeBatch(g, edges.handover, 'rgba(203,213,225,0.55)', [2, 4]);
      strokeBatch(g, edges.message.map(function (m) { return [m.p, m.q]; }), 'rgba(241,245,249,0.85)', [6, 4]);
      g.setLineDash([]);

      // phase headings over open workflows
      g.font = '600 10px system-ui, -apple-system, "Segoe UI", sans-serif';
      g.textAlign = 'center';
      S.scene.wfById.forEach(function (wf) {
        if (S.scene.clusters.has(wf.id)) return;
        var phases = wf.phases || [];
        var r = Math.max(30, L.PHASE_SPACING * Math.sqrt(Math.max(1, (wf.agentIds || []).length / Math.max(1, phases.length))) + 18);
        phases.forEach(function (name, i) {
          var c = phaseCentre(S.layout, wf, i);
          var p = project({ x: c.x, y: c.y - r, z: 0 }, S.cam, w, h);
          if (!p) return;
          g.fillStyle = S.scene.anyExpanded && S.expanded.indexOf(wf.id) < 0 ? 'rgba(148,163,184,0.35)' : 'rgba(148,163,184,0.9)';
          g.fillText((i + 1) + ' ' + cutName(name, 18), p.x, p.y);
        });
      });
      g.textAlign = 'left';

      // stars that do not animate
      var animating = shouldAnimate(gate());
      proj.forEach(function (pr) {
        if (animating && isAnimated(pr.item)) return;
        drawItem(g, pr, null);
      });

      // selection ring
      var selVid = S.selection ? visibleIdOf(S.scene, S.selection) : null;
      proj.forEach(function (pr) {
        if (pr.item.id !== selVid) return;
        g.globalAlpha = 0.85; g.strokeStyle = '#FFFFFF'; g.lineWidth = 1;
        g.beginPath(); g.arc(pr.x, pr.y, Math.max(12, (pr.item.type === 'cluster' ? 26 : 9) * pr.size), 0, Math.PI * 2); g.stroke();
        g.globalAlpha = 1;
      });

      // labels
      var onScreen = proj.filter(function (pr) { return pr.x > -20 && pr.x < w + 20 && pr.y > -20 && pr.y < h + 20; });
      var picked = selectLabels(onScreen, { selection: S.selection, zoomFactor: zf });
      var ids = new Set(picked);
      onScreen.forEach(function (pr) { if (ids.has(pr.item.id)) drawLabel(g, pr, picked.groups[pr.item.id]); });

      // message labels
      g.font = '11px system-ui, -apple-system, "Segoe UI", sans-serif';
      var placed = [];
      edges.message.forEach(function (m) {
        var p = project(m.p, S.cam, w, h), q = project(m.q, S.cam, w, h);
        if (!p || !q) return;
        // near the selected star, so it stays on screen after a fly-to; stacked when two meet
        var lx = clamp(p.x + (q.x - p.x) * 0.3, 60, w - 60), ly = clamp(p.y + (q.y - p.y) * 0.3, 20, h - 10);
        for (var n = 0; n < 8 && placed.some(function (b) { return Math.abs(b.y - ly) < 17 && Math.abs(b.x - lx) < 160; }); n++) ly += 18;
        placed.push({ x: lx, y: ly });
        pill(g, m.label, lx, ly - 6, '#F1F5F9');
      });

    }

    function drawAnim(t) {
      var g = actx;
      g.setTransform(S.dpr, 0, 0, S.dpr, 0, 0);
      g.clearRect(0, 0, S.w, S.h);
      if (!S.graph || t == null) return; // not animating: animated items were drawn on the static layer
      S.projected.forEach(function (pr) { if (isAnimated(pr.item)) drawItem(g, pr, t); });
    }

    function strokeBatch(g, segs, style, dash) {
      if (!segs.length) return;
      g.strokeStyle = style;
      g.setLineDash(dash || []);
      g.beginPath();
      segs.forEach(function (s) {
        var p = project(s[0], S.cam, S.w, S.h), q = project(s[1], S.cam, S.w, S.h);
        if (!p || !q) return;
        g.moveTo(p.x, p.y); g.lineTo(q.x, q.y);
      });
      g.stroke();
    }

    function sprite(g, img, x, y, d, alpha) {
      if (alpha <= 0.01 || d < 0.5) return;
      g.globalAlpha = clamp(alpha, 0, 1);
      g.drawImage(img, x - d / 2, y - d / 2, d, d);
    }
    function rays(g, x, y, lh, lv, alpha) {
      if (alpha <= 0.01) return;
      g.globalAlpha = clamp(alpha, 0, 1);
      g.drawImage(sprites.rayH, x - lh / 2, y - 3.5, lh, 7);
      g.drawImage(sprites.rayV, x - 3.5, y - lv / 2, 7, lv);
    }

    function drawItem(g, pr, t) {
      var it = pr.item, x = pr.x, y = pr.y, sz = pr.size, a = pr.alpha;
      if (it.type === 'cluster') { drawCluster(g, pr, t); return; }
      var fam = hasOwn(FAMILY_COLOURS, it.family) ? it.family : 'unknown', col = FAMILY_COLOURS[fam];
      var s = it.status;
      if (it.main) {
        var idle = s !== 'working';
        sprite(g, sprites.halo[fam], x, y, 64 * sz, a);
        rays(g, x, y, (idle ? 40 : 96) * sz, (idle ? 22 : 54) * sz, a * (idle ? 0.55 : 0.9));
        sprite(g, sprites.core, x, y, 13 * sz, a);
      } else if (s === 'working') {
        var tw = 1;
        if (t != null && S.twinklers.has(it.id)) tw = 0.82 + 0.18 * Math.sin(t * 4 + hashPhase(it.id));
        sprite(g, sprites.halo[fam], x, y, 54 * sz * tw, a);
        rays(g, x, y, 72 * sz * tw, 38 * sz * tw, a * 0.9);
        sprite(g, sprites.core, x, y, 9 * sz, a);
      } else if (s === 'quiet') {
        var blink = t != null && Math.sin(t * 1.6 + hashPhase(it.id)) < 0 ? 0.45 : 1;
        sprite(g, sprites.halo[fam], x, y, 26 * sz, a * blink);
        rays(g, x, y, 18 * sz, 10 * sz, a * 0.45 * blink);
        sprite(g, sprites.core, x, y, 7 * sz, a * blink);
        g.globalAlpha = clamp(a * blink, 0, 1);
        g.fillStyle = '#FFFFFF';
        g.font = '700 11px system-ui, -apple-system, sans-serif';
        g.fillText('!', x + 5 * sz, y - 4 * sz);
      } else if (s === 'failed') {
        var r = 4.5 * sz;
        g.globalAlpha = clamp(a, 0, 1);
        g.fillStyle = '#111827';
        g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill();
        g.strokeStyle = col; g.lineWidth = 1; g.stroke();
        g.strokeStyle = '#FFFFFF'; g.lineWidth = 1.4;
        var k = r * 0.5;
        g.beginPath(); g.moveTo(x - k, y - k); g.lineTo(x + k, y + k); g.moveTo(x + k, y - k); g.lineTo(x - k, y + k); g.stroke();
        g.lineWidth = 1;
      } else if (s === 'waiting') {
        g.globalAlpha = clamp(a * 0.9, 0, 1);
        g.strokeStyle = col; g.lineWidth = 1;
        g.setLineDash([2, 2]);
        g.beginPath(); g.arc(x, y, 3.8 * sz, 0, Math.PI * 2); g.stroke();
        g.setLineDash([]);
      } else {
        // done, abandoned, idle (non-main): small steady point
        sprite(g, sprites.haloSoft[fam], x, y, 18 * sz, a);
        sprite(g, sprites.core, x, y, 4.5 * sz, a * 0.9);
      }
      g.globalAlpha = 1;
    }

    function drawCluster(g, pr, t) {
      var it = pr.item, sm = it.summary, x = pr.x, y = pr.y, a = pr.alpha;
      var base = Math.min(20, 9 * Math.sqrt(sm.total / 8)) * pr.size;
      var working = sm.counts.working > 0;
      sprite(g, sprites.clusterHalo, x, y, base * 5, a);
      rays(g, x, y, base * (working ? 5 : 3), base * (working ? 2.6 : 1.8), a * (working ? 0.75 : 0.35));
      sprite(g, sprites.core, x, y, base * 1.1, a);
      var n = Math.max(1, sm.phaseStates.length), seg = Math.PI * 2 / n, gap = Math.min(0.18, seg * 0.2);
      var r = base * 1.25;
      g.lineWidth = Math.max(1.5, base * 0.18);
      for (var i = 0; i < n; i++) {
        var ps = sm.phaseStates[i] || 'future';
        var al = ps === 'done' ? 0.9 : ps === 'running' ? (t != null ? 0.5 + 0.35 * Math.sin(t * 3) : 0.7) : 0.18;
        g.globalAlpha = clamp(a * al, 0, 1);
        g.strokeStyle = '#FFFFFF';
        var s0 = -Math.PI / 2 + i * seg + gap / 2;
        g.beginPath(); g.arc(x, y, r, s0, s0 + seg - gap); g.stroke();
      }
      g.lineWidth = 1;
      g.globalAlpha = 1;
    }

    function hashPhase(id) {
      var h = 0;
      for (var i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) | 0;
      return (h & 1023) / 163;
    }

    function drawLabel(g, pr, group) {
      var t = group ? groupLabelText(pr.item, group) : labelText(pr.item, S.presentation);
      var selected = pr.item.id === S.selection || pr.item.id === 'wf:' + S.selection;
      var off = pr.item.type === 'cluster' ? 1.25 * Math.min(20, 9 * Math.sqrt(pr.item.summary.total / 8)) * pr.size + 8 : pr.item.main ? 14 : pr.item.status === 'quiet' ? 16 + 6 * pr.size : 9;
      var x = pr.x + off, y = pr.y - 4;
      var a = clamp(Math.max(pr.alpha, 0.5), 0, 1);
      g.font = (selected ? '700 ' : '600 ') + '11px system-ui, -apple-system, "Segoe UI", sans-serif';
      var wpx = g.measureText ? g.measureText(t.name).width : t.name.length * 6.4;
      g.font = '10px system-ui, -apple-system, "Segoe UI", sans-serif';
      var wsub = t.sub && g.measureText ? g.measureText(t.sub).width : t.sub.length * 5.6;
      var bw = Math.max(wpx, wsub) + 8, bh = t.sub ? 27 : 15;
      g.globalAlpha = a * 0.55;
      g.fillStyle = '#070B16';
      g.fillRect(x - 4, y - 11, bw, bh);
      g.globalAlpha = a;
      g.font = (selected ? '700 ' : '600 ') + '11px system-ui, -apple-system, "Segoe UI", sans-serif';
      g.fillStyle = '#F1F5F9';
      g.fillText(t.name, x, y);
      if (t.sub) {
        g.font = '10px system-ui, -apple-system, "Segoe UI", sans-serif';
        g.fillStyle = '#A3B1C6';
        g.fillText(t.sub, x, y + 12);
      }
      g.globalAlpha = 1;
    }

    function pill(g, text, x, y, colour) {
      var wpx = g.measureText ? g.measureText(text).width : text.length * 6;
      g.globalAlpha = 0.8; g.fillStyle = '#0B1122';
      g.fillRect(x - wpx / 2 - 5, y - 11, wpx + 10, 16);
      g.globalAlpha = 1; g.fillStyle = colour; g.textAlign = 'center';
      g.fillText(text, x, y);
      g.textAlign = 'left';
    }

    // ---- hit testing (linear scan, nearest within radius, front-most wins ties)
    function hit(x, y) {
      var best = null, bestD = Infinity;
      for (var i = S.projected.length - 1; i >= 0; i--) {
        var pr = S.projected[i];
        var r = Math.max(9, (pr.item.type === 'cluster' ? 22 : pr.item.main ? 12 : 7) * pr.size);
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
    function input() { S.lastInput = E.now(); S.userMoved = true; }
    function pan(dx, dy) {
      var c = S.cam, cy = Math.cos(c.yaw), sy = Math.sin(c.yaw), cp = Math.cos(c.pitch), sp = Math.sin(c.pitch);
      var k = 1 / c.zoom;
      c.tx -= (cy * dx + (-sy * sp) * dy) * k;
      c.ty -= (cp * dy) * k;
      c.tz -= ((-sy) * dx + (-cy * sp) * dy) * k;
    }
    function rotate(dyaw, dpitch) {
      S.cam.yaw += dyaw;
      S.cam.pitch = clamp(S.cam.pitch + dpitch, -1.45, 1.45);
    }
    function zoomBy(f) {
      S.cam.zoom = clamp(S.cam.zoom * f, (S.cam.baseZoom || 1) * 0.25, (S.cam.baseZoom || 1) * 12);
      S.flight = null;
      input(); updateLoop(); invalidate();
    }

    on(canvas, 'pointerdown', function (e) {
      if (e.button != null && e.button !== 0) return; // primary button / touch / pen only
      input();
      var p = localXY(e);
      pointers.set(e.pointerId, p);
      if (canvas.setPointerCapture) try { canvas.setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
      if (pointers.size === 2) {
        var ps = Array.from(pointers.values());
        pinch = { d: Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y) || 1 };
        down = null;
        return;
      }
      down = { x: p.x, y: p.y, lx: p.x, ly: p.y, shift: e.shiftKey, moved: false };
      S.flight = null;
    });
    on(canvas, 'pointermove', function (e) {
      var p = localXY(e);
      if (pointers.has(e.pointerId)) pointers.set(e.pointerId, p);
      if (pinch && pointers.size === 2) {
        var ps = Array.from(pointers.values());
        var d = Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y) || 1;
        zoomBy(d / pinch.d); pinch.d = d;
        return;
      }
      if (down) {
        var dx = p.x - down.lx, dy = p.y - down.ly;
        if (!down.moved && Math.hypot(p.x - down.x, p.y - down.y) < 4) return;
        if (!down.moved) { down.moved = true; S.dragging = true; updateLoop(); }
        down.lx = p.x; down.ly = p.y;
        if (down.shift || e.shiftKey) pan(dx, dy); else rotate(dx * 0.006, -dy * 0.006);
        input();
        S.staticDirty = true;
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
      if (S.dragging) { S.dragging = false; updateLoop(); invalidate(); }
      if (wasDrag || e.type === 'pointercancel') return;
      var p = localXY(e), h = hit(p.x, p.y);
      if (!h) { if (S.selection !== null) { S.selection = null; onSelect(null); invalidate(); } return; }
      if (h.type === 'cluster') { expand(h.wf.id); focusCluster(h.wf.id); return; }
      S.selection = h.id;
      onSelect(h.id);
      focusOn(h.id);
    }
    on(canvas, 'pointerup', endPointer);
    on(canvas, 'pointercancel', endPointer);
    on(canvas, 'pointerleave', function () { if (S.hover !== null && !down) { S.hover = null; onHover(null); } });
    on(canvas, 'wheel', function (e) {
      if (e.preventDefault) e.preventDefault();
      zoomBy(Math.exp(-clamp(e.deltaY, -200, 200) * 0.0015));
    }, { passive: false });
    on(canvas, 'keydown', function (e) {
      var k = e.key, used = true;
      if (k === 'ArrowLeft') rotate(-0.12, 0);
      else if (k === 'ArrowRight') rotate(0.12, 0);
      else if (k === 'ArrowUp') rotate(0, -0.08);
      else if (k === 'ArrowDown') rotate(0, 0.08);
      else if (k === '+' || k === '=') { zoomBy(1.25); return stop(e); }
      else if (k === '-' || k === '_') { zoomBy(0.8); return stop(e); }
      else if (k === 'f' || k === 'F') { doFit(true); return stop(e); }
      else if (k === 'r' || k === 'R') { api.reset(); return stop(e); }
      else if (k === ' ' || k === 'Spacebar') { api.toggleOrbit(); return stop(e); }
      else used = false;
      if (used) { input(); S.flight = null; invalidate(); stop(e); }
    });
    function stop(e) { if (e.preventDefault) e.preventDefault(); }

    function focusCluster(wfId) {
      var wf = S.scene.wfById.get(wfId);
      if (!wf) return;
      var c = workflowCentre(S.layout, wf);
      S.userMoved = true;
      flyTo({ tx: c.x, ty: c.y, tz: c.z, zoom: Math.max(S.cam.zoom, S.cam.baseZoom * 1.6) }, true);
    }

    function setReduced(b) {
      S.reduced = !!b;
      if (S.reduced) { setOrbit(false); if (S.flight) { S.cam = Object.assign({}, S.cam, S.flight.to); S.flight = null; } }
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
        if (newSession) { S.expanded = []; S.fitted = false; S.userMoved = false; S.flight = null; setOrbit(false); S.cam = newCamera(); }
        rebuild();
        // fit on the first graph with stars to show (and on a new session); later updates never move
        // the camera, except until the user has touched it while the first view has under 2 stars
        if (graph && !S.userMoved && (!S.fitted || S.fitCount < 2)) doFit(false);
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
      fit: function () { input(); doFit(true); },
      collapseAll: function () { S.expanded = []; rebuild(); doFit(true); },
      zoomIn: function () { zoomBy(1.25); },
      zoomOut: function () { zoomBy(0.8); },
      reset: function () {
        input();
        var c = Object.assign({}, S.cam, { yaw: 0, pitch: PITCH0 });
        S.cam.yaw = 0; S.cam.pitch = PITCH0;
        flyTo(fitCamera(visiblePoints(), c, S.w, S.h), true);
      },
      toggleOrbit: function () {
        if (S.reduced) { setOrbit(false); return false; }
        setOrbit(!S.orbiting);
        input();
        updateLoop();
        return S.orbiting;
      },
      expand: function (wfId) { expand(wfId); focusCluster(wfId); },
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
        S.graph = null; S.projected = []; S.scene = buildScene(null, null, {});
      },
      // dev only: perf counter for the demo page
      _stats: function () {
        var d = S.stats.durations, sum = 0;
        for (var i = 0; i < d.length; i++) sum += d[i];
        return { avgFrameMs: d.length ? sum / d.length : 0, framesLast10s: S.stats.stamps.length,
          interval: sched.interval(), pending: sched.pending(), listeners: listeners.length };
      },
      _redrawNow: function () { S.staticDirty = true; frame(); },
      _camera: function (patch) { if (patch) { Object.assign(S.cam, patch); S.staticDirty = true; } return Object.assign({}, S.cam); }
    };
    return api;
  }

  var AgentMap = {
    create: create,
    pure: {
      FAMILY_COLOURS: FAMILY_COLOURS, PRI: PRI, cutName: cutName, sunflower: sunflower,
      newLayout: newLayout, layoutGraph: layoutGraph, phaseCentre: phaseCentre, workflowCentre: workflowCentre,
      newCamera: newCamera, project: project, fitCamera: fitCamera,
      clusterSummary: clusterSummary, isClusterable: isClusterable, expandList: expandList,
      buildScene: buildScene, visibleIdOf: visibleIdOf, labelPriority: labelPriority, labelText: labelText,
      selectLabels: selectLabels, groupLabelText: groupLabelText, selectEdges: selectEdges, anyWorking: anyWorking,
      shouldAnimate: shouldAnimate, frameInterval: frameInterval, pickTwinklers: pickTwinklers,
      createScheduler: createScheduler
    }
  };
  root.AgentMap = AgentMap;
})(typeof globalThis !== 'undefined' ? globalThis : this);
