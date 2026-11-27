Audit - WP-06
Base: 273c03a + WP-06 files (static/map.js 1202 lines, tests/js/map-demo.html, map-demo-data.js, map.layout/scene/loop.test.mjs, its CHANGELOG lines, spec 4.4)
Verdict: APPROVE

High:   none.
Medium: none.

Low:
- map.js drawItem / familyName / FAMILY_COLOURS lookups - `FAMILY_COLOURS[it.family]` is a plain object, so a family such as "constructor" passes the check and `sprites.halo["constructor"]` is a function; drawImage would throw inside rAF and the frame chain would stop. The server only sends opus/sonnet/haiku/fable/other/unknown (model_family), so not reachable today. Use `Object.prototype.hasOwnProperty` or a Map, and wrap `frame()` in try/catch so one bad item cannot freeze the map.
- Tests: nothing pins the devicePixelRatio cap (mutating DPR_CAP 1.5 -> 3 leaves all 31 tests green) - the cap is in the code (map.js:635) but untested. Also `ac.abort()` in destroy is redundant with the manual removeEventListener (equivalent mutant), and the reduced-motion check in setReduced is double-covered by toggleOrbit and frame (equivalent).
- map.js frameInterval - drag and fly frames (15/30 fps) are not gated on reduced motion. Drag is user input and flights are already cuts under reduced motion, so this is consistent with spec 4.4; noting it because "reduced motion -> no frames" is true only for passive animation.
- Layout: a workflow that grows past 8 agents flips from open stars to a cluster (stars vanish into it). Matches "starts collapsed" in spec 4.4, positions never move; the page may want to tell the user.
- Pointer: any mouse button starts a drag/select (no `e.button` check), so a right-click selects. Cosmetic.

Interface (WP-05 contract): create(canvas, {onSelect, onHover}), setGraph, setSelection (echo-safe), setDim, setReducedMotion, setPresentation, fit, collapseAll, destroy all present, extras zoomIn/zoomOut/reset/toggleOrbit/expand and dev-only _stats/_redrawNow/_camera. Classic script setting globalThis.AgentMap, as decided.

destroy(): sets a flag, stops the scheduler (rAF and timer), aborts and also removes every listener registered through `on()` (canvas pointer/wheel/key, document visibilitychange, matchMedia change), disconnects ResizeObserver and IntersectionObserver, removes the overlay canvas, drops graph and scene. Test checks listeners, observers, timers and overlay; mutations removing the overlay or ro.disconnect fail it.

Loop gating: interval = 0 unless visible AND on screen; flight 30 fps, drag/orbit 15 fps, working 10 fps only when shouldAnimate (working, visible, on screen, not reduced). invalidate() schedules nothing when hidden or off screen; the scheduler keeps at most one pending wake-up. Mutations dropping the visible check, the off-screen gate, the twinkle cap or the orbit stop fail tests. Demo (headless Chrome, 1440x900, 501 agents): avg frame 7.95 ms, 2 frames in 10 s when idle, screenshot shows main, cluster rings with `wf N: name done/total` and worst status, failed and quiet marks, labels with no overlap.

Spec 4.4 rules: 12 star labels in the stated priority order, cluster labels outside the budget capped at 6 (mutations 13 / 7 fail), overlap skip keeps failed/quiet/selected, done labels only at 1.6x or selected, names cut at 22, clusters for >8 agents, max 2 open (mutation fails), others dim to 30%, search dim 15%, started line only for non-waiting agents and one line per workflow, one handover per phase pair for open workflows, message lines only for the selected star with "×n" to clusters, presentation mode replaces the summary with "message" / "message xN" (mutation fails). Layout is append-only (positions keyed by id, never recomputed; mutation fails).

Security: no innerHTML, insertAdjacent, eval, new Function, fetch, XHR, WebSocket, EventSource, Image or URL use anywhere in map.js. Agent names, workflow names and summaries are drawn only with canvas fillText (cut by cutName); the one DOM write is a constant aria-label and `style` properties on the overlay canvas (CSP-safe). The demo page loads only map.js and map-demo-data.js from disk, no external resources.

Performance: hit testing is a linear scan with no allocation; label selection sorts the visible items once and compares each against at most 18 placed boxes; 50 label+edge passes over 501 agents took 8 ms in Node. Static redraw allocates per drag/orbit frame (projection list, edge arrays), acceptable at 15 fps (measured 7-8 ms); the 10 fps working loop only redraws the animation layer. DPR capped at 1.5, canvas sized on ResizeObserver only. Keyboard handlers are on the canvas, so they act only when it has focus.

Checked:
- `node --test 'tests/js/map.*.test.mjs'`: 31 tests, all pass.
- Mutations on a scratch copy (real files untouched; my first attempt to mutate in place was blocked and changed nothing): caught - labels 13, cluster labels 7, max open 3, hidden-tab gate, off-screen gate, overlay removal, ro.disconnect, presentation summaries, append-only, twinkle cap, waiting edge; survived - DPR cap (Low), ac.abort and reduced-orbit guard (equivalent).
- Headless Chrome screenshot of tests/js/map-demo.html; no processes left running.
- Not checked: drag/zoom feel on a real display and touch pinch (lead), behaviour with the real WP-05 page and a real CSP header, the unpublished WP-04/05 files.

---

Confirmation audit - WP-06
Base: 273c03a + WP-06 files after the author's fixes (map.js, tests/js/map.*)
Verdict: APPROVE

High:   none.
Medium: none.

Low:
- Real integrated page (screenshot /private/tmp/claude-501/-Users-hainguyen-Documents-Project/55f9a716-4ea3-4028-97fa-913a52c6d93c/scratchpad/aud05/integrated.png, 301-agent fixture): the right-most cluster label "wf 2: audit-sweep" is clipped by the canvas edge. `fitCamera` keeps a 140 px right margin but a cluster label can be about 190 px wide. Widen the margin for cluster labels or flip labels to the left of the star near the edge.
- Tests do not really pin two of the fixes: replacing `hasOwn` by `!!o[k]` and re-throwing in the `frame()` catch both leave all map tests green (the test's fake 2D context does not throw on a bad sprite). The behaviour is right in code and in the Chrome run; make the fake `drawImage` throw on a non-canvas to pin it.
- Overlap rule is now strict: a failed star whose label overlaps an earlier failed one gets no label of its own unless 3+ group into "N failed" (spec 4.4 says so; the tree's Needs attention group still lists it). Noting because earlier the spec kept failed/quiet labels always.
- Auto-fit mutation (`doFit` only on a new session) survives; the first graph is always a new session, so this is an equivalent mutant.

AUD-06 findings by name:
- FAMILY_COLOURS prototype keys - fixed: `hasOwn` for family colour and name lookups, plus a "constructor" / "__proto__" test (see the test-strength Low above).
- DPR cap untested - fixed: mutation 1.5 -> 3 now fails a test.
- Any mouse button selects - fixed: `e.button !== 0` returns; mutation fails a test.
- Bad frame stopping the loop - fixed: `frame()` wraps `drawFrame()` in try/catch, resets dirty flag and flight, logs one console error; chain continues.
- Reduced-motion drag/fly frames, workflow flips to cluster: unchanged, accepted.
New code: label groups (`selectLabels` now skips any overlapping label and counts it on the placed one; "6 quiet" only for 3+ stars of one status; selected placed first; overlap boxes widened) - mutations making overlap conditional or lowering the 3-star threshold fail 3 and 1 tests; label text still canvas-only, group text built from `cutName`d names and numbers. Auto-fit on the first non-empty graph and on a session change, never after the user moved the camera (`userMoved` set by input, focusOn, reset) - mutation fitting on every update fails a test. `onOrbitChange` wrapped in try/catch, called from one `setOrbit` helper (idle stop, toggle, reduced motion, session change); mutation on the idle-stop path fails a test.

Checked:
- `node --test 'tests/js/*.test.mjs'`: 69 pass. Mutations on a scratch copy (real files untouched).
- Real page in headless Chrome over CDP: map fitted (all 3 workflow clusters and the main star in view), labels: "Main session", "4 failed / Direct task 4 and 3 more" group, three cluster labels, no overlap or pile-up; frame average 1 ms, interval 0 (nothing working), 5 frames in 10 s.
- Not checked: drag and pinch by hand, a working-stars live session, long names near the left edge.
