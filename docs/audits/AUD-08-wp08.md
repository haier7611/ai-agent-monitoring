Audit - WP-08 (Flat 2D map)
Base: ed809f1 + working tree
Verdict: REQUEST CHANGES

High:   none

Medium:
- ai_agent_monitoring/static/map.js:148-183, 207-216 (ensureWorkflow / placeWorkflowAgent) - a workflow lane is sized once, from the agents known when the workflow first appears, and a lane's height is fixed then. Agents that arrive later in a phase beyond `rows x sub` keep growing downwards (append-only) but the lane below is not pushed, so dots of two workflows pile on each other. The server's `total` is `len(ids)` at the time (graph.py:726), so a workflow that shows up with 1-2 agents and then receives many is the normal live case, not a corner case. Probe (node, vm-loaded map.js, two workflows of 2 agents, 58 more arrive in workflow "a" phase 1): a spans y -9..1053, b sits at y 105..123, so ~50 of a's dots land on b's lane. Breaks the WP-08 acceptance line "no pile-ups" in the live multi-workflow case, and no test covers late growth against a neighbouring lane (the "adding agents never moves existing ones" test only checks stability). Not seen in the fixtures (they are built whole). Fix options: (a) when a phase outgrows its sized column, open extra sub-columns to the right inside PHASE_GAP up to a cap, then down; (b) reserve lane height from the largest plausible growth and recompute only lanes not yet created; (c) accept it as a known trade-off, put it on the board with the probe, and add a test that documents the overlap. The lead may downgrade to Low under (c).

Low:
- docs/15-product-spec.md:47 (4.2 "flies to"), :83 (4.5 "flies to it"), :207 (acceptance box "reduced motion turns off orbit and twinkle") still describe the removed behaviour. Judging the author's known gap 3: real, but doc-only and outside WP-08's file list (shared spec); fix in the same merge as this WP (CLAUDE.md rule 3). Also docs/00-board.md:16 still lists "onOrbitChange" (AUD backlog item, now moot). Spec 4.4 says direct columns "grow downwards" after wrapping, but `alt()` alternates up and down from the centre row (map.js:72, 103); say "grow both ways" or change the layout.
- Known gap 1 (large session fits small at 390 px): judged Low, accepted. Screenshot aud08/large-390.png: 300 agents, dots about 3 px, four failed crosses and the "4 failed" summary overlap in one blob, the map is usable only after zooming. Causes: (1) lane geometry reserves the full phase width even while a workflow is a collapsed cluster, so the collapsed clusters sit far away (map.js:164-183, workflowCentre) and set the fit; (2) `sceneBoxes` adds a label box for every non-done dot (map.js:553-563), although at most 12 labels are ever drawn, which is pessimistic on the right/left edge. Suggested later: fit boxes for collapsed clusters at a compact position, or fit to main + direct block on narrow canvases. Works as specified (everything inside), just not pleasant on a phone. Real-device check still needed (see Checked).
- Known gap 2 (labels cover the next sub-column's dots when zoomed in): judged Low, accepted. Labels have a 0.78-alpha BG box and are drawn after the dots (map.js:1102-1127); the 12-label cap and the overlap rule bound it, and a bigger zoom separates the columns. Could not reproduce in the fixtures (21 direct agents = one column; expanded wf 2 shows no cover, aud08/expand-wf2.png), so unconfirmed by eye.
- Test gaps (mutations that survived): box heights in `sceneBoxes` (`box.t` set to r) - no test fails; `doFit` not passing `insets()` to `fitView`, and an unguarded throwing `insets()` - no test builds a map with an `insets` option, only `fitView` is tested with insets (map.layout.test.mjs:150); `focusOn` not setting `userMoved` - no test fails. Aborting the AbortController in destroy is redundant (listeners are also removed by hand), so that survivor is harmless.
- `insets()` in app.js:92-99 treats the legend (250 px wide, top right) as a full-width top band, so the fit wastes that vertical space on the left; on the 1440 view the fitted large session sits lower than it needs to. Cosmetic.
- When zoomed, the legend and the map button row cover dots and labels (aud08/zoom-main.png, select-tree.png: label "Direct task 3" runs into the "Drag to pan" hint, "Direct task 2" is hidden behind the legend). Expected with overlays; legend has pointer-events none so clicks still reach dots. Cosmetic.
- app.js:2 comment still says "(WP-06"; harmless.

Checked:
- Read: agents/auditor.md, CLAUDE.md, WP-08, spec 4.4 (as rewritten), ADR-012, map.js in full (1320 lines), the app.js / index.html / app.css diff, CHANGELOG diff (WP-08 lines match what was built), tests/js/map.* names.
- Ran: `node --test 'tests/js/*.test.mjs'` 75 pass / 0 fail; tests.test_static_page 9 OK (no inline script/style, no innerHTML). Full `python3 -m unittest discover -s tests`: 2 failures in tests/test_service.py (WP-09, in flux, not WP-08 files; not audited here).
- No 3D/orbit leftovers: grep of ai_agent_monitoring/, tests/js, scripts for orbit/yaw/pitch/twinkle/sprite/fly/flight finds only the removal test and ordinary words. `project()` is a 2D scale + translate. StubMap in app.js needs no orbit methods. Remaining `toggleOrbit` text only in the negative test and old WP/PLAN docs.
- Interface used by app.js: create / setGraph / setSelection / setDim / setReducedMotion / setPresentation / fit / collapseAll / destroy / zoomIn / zoomOut / reset / expand all exist; zoom buttons hide if a method is missing. `insets()` is guarded by try/catch and `null` = none, is called only on fit/resize, and fitView drops oversized insets (more than half the canvas) and centres in the free area (math checked).
- Layout: append-only holds (gridCell, frozen direct/nested widths, nested placement, lane order); sub-column wrap covered by unit tests and seen in aud08/expand-wf2.png (clean, headings and phase names not clipped). The late-growth overlap above is the exception.
- Label-aware fit: unit test plus mutation (main label extent) caught; seen fitted at 1440 and 390 with labels inside. Selecting from the tree centres at once (screenshot: selected dot at the canvas centre, detail panel filled, no animation); clicking a cluster expands and fits that workflow.
- Gating: reviewed `shouldAnimate` / `frameInterval` / `invalidate` / scheduler; mutations (reduced-motion gate removed, hidden/off-screen check removed, gate always on) were each caught by the loop tests; the idle case draws once then schedules nothing. Pulse not seen live: the fixtures have 0 working agents, so a real-stack pulse and a CPU reading are not checked.
- destroy(): test asserts all listeners, observers, timers and the overlay canvas are gone and later calls are ignored; mutation (overlay left in place) caught.
- Security: map.js has no innerHTML, eval, Function, fetch, XHR, WebSocket or storage use; text is only drawn with fillText; no network. The only fetch in app.js is the existing token-bearing `/api/agent` call (not in this WP).
- Legend/dot CSS: the `.dot.fam-*` glow removal only affects the legend and the detail title dot (tree rows use `tag-*` text colours, not `.dot`). Screenshots: legend dots and the detail dot (purple) look right, flat, no clipping.
- Own screenshots (headless Chrome against fixtures, server on 7451, stopped afterwards): /private/tmp/claude-501/-Users-hainguyen-Documents-Project/55f9a716-4ea3-4028-97fa-913a52c6d93c/scratchpad/aud08/ - large-1440.png, large-390.png, small-1440.png, small-390.png, zoom-main.png, select-tree.png, expand-wf1.png, expand-wf2.png. Mutations ran on a copy in the scratchpad; the repo was not touched.
- Not checked: a real phone (touch pan, pinch, 48 px targets), a real live session with growing workflows, RAM/CPU on a running browser (the author's 6.4 ms -> 1.6 ms frame figure is not re-measured), `scripts/real_check.py` (no backend change).

---

Confirmation audit - WP-08 (appended)
Base: ed809f1 + working tree
Verdict: APPROVE

High:   none
Medium: none (the lane-overlap Medium is fixed, see below)
Low:
- docs/15-product-spec.md:219 still says the deep link is "not handled by the page yet ... Follow-up". Stale now that spec 4.3 and the code handle it; reword in the same merge.
- Restack moves whole lanes (existing dots of lower lanes change y by one shared offset, map.js:191-205), so "a new agent never moves existing dots" holds only inside a lane. Documented in spec 4.4 per the brief; the view is not re-fitted, so a pushed-down lane can leave the current view. Accepted trade-off.
- Screenshot of two growing workflows not taken: the fixtures are static, so growth cannot be shown in the page. Covered by a node probe instead (below).

AUD-08 findings, by name:
- Medium "lane sized once, late agents pile on the next lane": FIXED. Same probe, now 3 lanes (2 agents each), 58 agents arrive in lane a: a y -9..1053, b 1149..1167, c 1263..1281, no overlap; a's first dots unmoved. Then 30 arrive in b: c shifts to 1803, no duplicate positions. New test 'a growing workflow pushes the lanes below it down...' catches mutations "no restack" and "restack without shift".
- Low spec 4.2 / 4.5 / :207 stale wording: FIXED (grep for flies/orbit in the spec is empty). Board line 16 not rechecked (lead's file).
- Low surviving mutations: FIXED. fit label top (box.t), doFit without insets(), unguarded insets(), focusOn without userMoved: each now fails a test.
- Known gaps 1 and 2 (small fit at 390 px, labels over the next sub-column): unchanged, still Low and accepted. insets-as-full-band, overlay cover and "grow downwards" wording: not re-judged, cosmetic.

Deep link (store.js:383-404, app.js:27-37, 585-591):
- Selects only a listed session: yes. `chooseSession` returns an id only from `state.sessions` (find by id); an unlisted, malformed or over-64 id falls back to the last session, then the most recent live one, else null. The id must also match /^[A-Za-z0-9_-]{1,64}$/.
- URL value in the DOM: none. `launch.session` is only compared against the list; the token is only stored in sessionStorage and sent as a header/`t` to the API; nothing from the URL is written to the DOM (no innerHTML in the page).
- Stripped before another script reads it: `takeLaunch()` is the first call in `boot()` and runs `history.replaceState` synchronously. The only other script, map.js (classic, loaded first), never touches `location` (grep: only app.js:30 does). Hash and other params are kept, as tested.

Checked: `node --test 'tests/js/*.test.mjs'` 82 pass / 0 fail; six mutations on a scratchpad copy of map.js, all caught; spec grep; probes above. Not checked: a real live growing workflow in the browser, the menu bar app's link (WP-10), Python suite (WP-09).
