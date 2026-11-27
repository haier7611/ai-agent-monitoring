# WP-06 - Star map

**Status:** Built, awaiting audit (in parallel with WP-04 and WP-05) &nbsp;|&nbsp; **Depends on:** WP-03 (graph JSON) &nbsp;|&nbsp; **ADR:** ADR-003, 009 &nbsp;|&nbsp; **Audit:** -

## Goal

The centre of the page (spec 4.4): the 3D starlight agent map for 300-500 agents, light on CPU.

## Scope

- **In (files owned):** `ai_agent_monitoring/static/map.js`, a dev-only demo page `tests/js/map-demo.html` + `tests/js/map-demo-data.js` (synthetic graph of ~500 agents incl. 3 workflows), JS unit tests under `tests/js/map.*.test.mjs` run with `node --test`.
- **Out:** index.html/app.js/store.js/app.css (WP-05), any Python change.

## Approach

- Implements exactly the interface in WP-05 "Map interface". No dependencies, no WebGL; Canvas2D with two layers (static: edges batched per style, done stars; animation: working stars only), pre-rendered star sprite per model family (white core, family-tinted halo, horizontal + vertical rays). devicePixelRatio capped at 1.5. Linear-scan hit testing.
- Layout: deterministic, append-only (spec 4.4) - main at left, direct agents column, workflows as phase columns; positions keyed by agent id and kept across `setGraph` calls.
- Camera: near-flat pitch about -15 deg, yaw/pitch/zoom/pan; drag rotate, Shift+drag pan, wheel/pinch zoom, Fit, Collapse all, Orbit opt-in (stops after 60 s idle), fly-to on selection; reduced motion = cuts, no orbit, no twinkle.
- Clusters for workflows over 8 agents (neutral halo, segmented phase ring, label `wf N: name done/total` + worst status); max 2 expanded; others dim to 30%.
- Status visuals, 12-label budget with the priority order, edges (started faint, one handover per phase pair, messages only for the selected star's neighbours, "×n" to collapsed clusters) - all as spec 4.4.
- Render loop only while something is working AND `document.visibilityState === 'visible'` AND the canvas is on screen (IntersectionObserver) AND reduced motion is off: 10 fps; drag/orbit 15 fps; otherwise draw on change only.
- Keyboard handlers for the map (arrows, +/-, F, R, Space) when the canvas has focus.
- Colours: opus #A78BFA, fable #F472B6, sonnet #2DD4BF, haiku #A3E635, other/unknown #CBD5E1 (by `family`).

## Acceptance criteria

- [x] Demo page with 500 agents renders, drags, zooms and selects smoothly in Chrome (lead checks; report frame time from a small built-in perf counter). Headless Chrome, 1440x900, 501 agents: full redraw of both layers about 7-8 ms including a forced GPU read-back (`?bench`); frames in the last 10 s = 2 with nothing working (draw on change only). Lead still to check drag/zoom by hand.
- [x] Layout is append-only: adding agents never moves existing ones (unit test on the layout function).
- [x] Clusters, label budget (max 12, priority order) and edge rules covered by unit tests on the pure functions.
- [x] No animation frames are scheduled when nothing is working, the tab is hidden, or reduced motion is on (unit test with fake rAF/visibility).
- [x] Interface matches WP-05 exactly; `destroy()` removes all listeners and timers.

## Test plan

Keep pure functions (layout, projection, label budget, edge selection, cluster summary) separate from drawing so `node --test` can cover them. Lead checks the demo page in headless/visible Chrome.

## As built

- **Loading:** `map.js` is a classic script (lead decision) that sets `globalThis.AgentMap`; no ES module export. WP-05 loads it with a plain `<script src="/map.js">` before its own scripts. Node tests load it with `vm.runInThisContext`; the pure functions are on `AgentMap.pure`.
- **Interface:** exactly the WP-05 list, plus `zoomIn()`, `zoomOut()`, `reset()`, `toggleOrbit()` (returns the new state; always false under reduced motion) and `expand(workflowId)` for the page buttons and the tree. Optional create option `onOrbitChange(isOrbiting)`, called on every orbit on/off (button, Space, 60 s idle stop, reduced motion, new session). `setSelection` with the id already selected does nothing, so the page can echo `onSelect` back. Dev only: `_stats()`, `_redrawNow()`, `_camera()`.
- **Layers:** the given canvas is the static layer; `map.js` inserts an overlay canvas (pointer-events none, `element.style` only, CSP-safe) next to it for working/quiet stars and running cluster rings, and removes it on `destroy()`. The canvas's parent should be the positioned box (the overlay uses `offsetLeft/Top`).
- **Keyboard on the canvas:** arrows, +/-, F, R, Space. "/", Enter and Esc stay with the page (WP-05).
- **Empty states** are page text (WP-05); the map draws nothing for a graph with no agents.
- **Tests:** `node --test 'tests/js/*.test.mjs'` (Node 26 treats a bare `tests/js/` argument as a file and fails). Files: `map.layout.test.mjs`, `map.scene.test.mjs`, `map.loop.test.mjs`. Demo: open `tests/js/map-demo.html` from disk; query `?static`, `?expand=<wfId>`, `?select=<id>`, `?zoom=<x>`, `?bench`.
- **RAM:** browser only (no backend change). Per map: 13 small sprites (largest 128x128), one overlay canvas, one projected list of the visible items.

## Docs

Spec 4.4 if anything differs; CHANGELOG; this file's ticks.
