# WP-08 - Flat 2D map

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-06 &nbsp;|&nbsp; **ADR:** ADR-012 (overrides the 3D parts of ADR-009) &nbsp;|&nbsp; **Audit:** -

## Goal
Replace the 3D starlight rendering with the basic flat 2D flow in spec 4.4, keeping what worked (append-only layout, phase columns, clusters, label budget, selective edges, gating).

## Scope
- **In (files owned):** `ai_agent_monitoring/static/map.js`, `tests/js/map.*`, `tests/js/map-demo*`; in `static/app.js`, `index.html`, `app.css` ONLY the map controls (remove Orbit, rename hints to "Drag to pan - scroll to zoom", keep Reduced motion); spec 4.4 only if the build differs; CHANGELOG lines.
- **Out:** Python, store.js, tree/detail/session code, menu bar app.

## Approach
- Remove camera yaw/pitch/projection, orbit, flights, star sprites, rays, twinkle; 2D transform (scale + translate) only. Keep the interface (`create`, `setGraph`, `setSelection`, `setDim`, `setReducedMotion`, `setPresentation`, `fit`, `collapseAll`, `destroy`, `zoomIn`, `zoomOut`, `reset`, `expand`); `toggleOrbit`/`onOrbitChange` removed - update app.js accordingly.
- Tall phase columns wrap into sub-columns so a 254-agent phase stays readable; fit uses label extents so labels are not clipped at the edges (board item from AUD-05).
- Single canvas is fine if simpler; redraw on change only, plus the pulse loop under the existing gating.
- Measure: avg frame ms on the 500-agent demo; it should drop vs WP-06.

## Acceptance criteria
- [x] Spec 4.4 (flat 2D) met: dots by family colour, statuses, clusters, labels, lines, filters dim, keyboard, empty states.
- [x] No 3D/orbit code left; drag pans, wheel zooms around the pointer; selection centres without animation.
- [x] Append-only layout and sub-column wrap covered by unit tests; fit includes labels (unit test on bounds).
- [x] No frames scheduled when nothing is working, tab hidden, off screen, or reduced motion (existing tests kept passing).
- [x] `node --test 'tests/js/*.test.mjs'` passes; demo and integrated page screenshots look clean (no clipped labels, no pile-ups).

## Test plan
Unit tests on pure functions; headless Chrome screenshots of the demo and of the real page on fixtures (1440 and 390 px).

## As built
- `map.js` keeps the interface minus `toggleOrbit` / `onOrbitChange`; new optional create option `insets()` -> `{top, right, bottom, left}` (CSS px of page overlays) so fits avoid the legend and the map buttons; `app.js` passes it. Keys on the canvas: arrows pan, +/-, F.
- Layout: main at x 0; direct sub-columns of 24 from x 90; nested block after them (free cell nearest the parent's row); workflow lanes after that, phase sub-columns of 20 sized when the workflow first appears. A block freezes its width once something sits to its right, then grows downwards.
- Two canvases kept: static layer (redrawn on change, dots batched per colour) and an overlay for the pulse rings only.
- Pure functions added on `AgentMap.pure`: `gridCell`, `alt`, `phaseSpan`, `unproject`, `zoomAt`, `fitView`, `sceneBoxes`, `headings`. Removed: `sunflower`, `fitCamera`, `pickTwinklers`.
- Perf (headless Chrome, 1440x900, demo `?bench`, full redraw incl. overlay): 6.4 ms before -> 1.6 ms after.
- Known gap: on a 390 px phone the fit of a large session is small, because labels are kept inside the map; zoom in to read. Labels of dots in a multi-sub-column phase can cover the next sub-column's dots when zoomed in.
- RAM: browser only, smaller than WP-06 (no sprites); no backend change.
- AUD-08 fixes: lanes stack top to bottom in order of first appearance and a growing lane pushes the lanes below it down (whole lanes only, no re-fit); tests for lane growth, fit box heights, `insets()` wiring and focus counting as a user move. Launch link `/?session=<id>` (for WP-10): `readLaunchParams` / `chooseSession` in `store.js`, used by `app.js`; `t` and `session` stripped with `replaceState`.

