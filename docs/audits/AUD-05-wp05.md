Audit - WP-05
Base: 273c03a + WP-05 files (static/index.html 117, app.js 655, store.js 583, app.css 249; tests/test_static_page.py, tests/js/page.*.test.mjs, page-helpers.mjs; CLAUDE.md Commands line; CHANGELOG lines; spec 4.1-4.3, 4.5). map.js (WP-06) and WP-04 Python not audited here.
Verdict: APPROVE

High:   none.
Medium: none.

Low:
- app.js renderDetail (early return when nothing is selected) - on deselect the detail data is dropped (`dropDetail`, fetch aborted) but the last task / steps / result / message text stays in the now-hidden `#d-task`, `#d-steps`, `#d-result`, `#d-msgs` nodes until the next selection overwrites it. In-browser only, hidden, never persisted, but spec 4.5 says "not kept after deselection". Clear those nodes (`replaceChildren()` / empty text) when `agent` and `wf` are both null.
- store.js schedule() - dropping the `env.isVisible()` check in `schedule` leaves all 61 JS tests green. A poll that is in flight when the tab goes hidden would then re-arm its timer while hidden (polling fallback only; the stream path closes on hidden). Add a test: hide the tab mid-fetch, resolve it, assert no timer is pending. Likewise `MAX_SESSION_CARDS = 200` (DOM bound) is not pinned by a test.
- app.css:77-81, 125 - buttons are `min-height: 36px` (task toggle 32px); only tree rows grow to 48px under `pointer: coarse`. CLAUDE.md says touch targets >= 48 px; spec 4.5 scopes 48px to rows. Raise `.btn`, `.seg-btn`, `.toggle`, `.chip-attn`, `.card-tasks-btn` under `(pointer: coarse)` before the page is used on a tablet.
- app.js:98-114 - after one EventSource failure to CLOSED the page sets `useStream = false` for good and polls for the rest of the tab's life; it never tries the stream again. Acceptable (documented, EventSource retries by itself while CONNECTING), noting only.
- server answers `/favicon.ico` 403 (author's follow-up; console noise only, WP-04 side).
- Focus inside the recycled tree buttons can show another row after mouse scrolling (author's known follow-up); keyboard navigation refocuses correctly.

XSS / DOM: no `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, `new Function`, dynamic `import()` or `on*` attributes anywhere (grep plus `test_static_page`). Every server-supplied string - project, entrypoint, task names and pids, other-tool names, agent / workflow / phase names, model, type, summaries, steps, results, message peers - reaches the DOM through `textContent` (helper `el()`, `setText`) or a `title`/`aria-label` string property, never as markup. The only `style` writes are CSSOM (`transform`, `paddingLeft`, `height`), allowed under `default-src 'self'`. Only classes taken from fixed whitelists (`FAMILY_LABEL` lookup guarded) are built from data; `famClass` uses the whitelist so data cannot inject a class. Row `dataset.index` is a number.

Token: read once from `?t=`, kept in `sessionStorage` (try/catch wrapper), removed with `history.replaceState`, sent as `X-Token` on every fetch (sessions, graph, agent) and as `?t=` only on the EventSource URL; never logged (no `console.*` anywhere), never written into a link or the DOM; `<meta name="referrer" content="no-referrer">`. Without a token the page shows only "Open the link printed by agentmon" and starts nothing. `window.__aam` (debug) exposes store/source/map but not the token (held only in closures).

Presentation mode (spec 4.2 as written: task, result, message and step text; names stay visible): `/api/agent` is never called while it is on (`fetchDetail` drops and aborts), the detail shows "hidden" for task, steps, result and messages, `map.setPresentation` hides edge summaries, and turning it on mid-request aborts the fetch (`ui.detailFor` guard also drops a late response). Preference remembered in `localStorage` with try/catch. Note for the lead: the coordinator brief asked for "ALL text"; the spec deliberately keeps agent names, so the map labels, tree rows and detail title remain visible - if the owner wants names hidden in client demos, that is a spec change.

Behaviour: filters and search only dim (tree rows get `is-dim`, `map.setDim`), never remove rows (mutation turning AND into OR fails a test); tree virtualised (pool grows to the visible window, 28-34 buttons for 535 rows per the author, `virtualWindow` unit-tested); session cards capped at 200, other tools and background tasks at 50; Esc clears selection (search box clears itself first), "/" focuses search unless typing; real `<button>`s with `aria-pressed` / `aria-expanded` / `aria-label`, `role="alert"` stopped banner, `:focus-visible` outline, `aria-live` detail. Data source: ETag `If-None-Match` polling (5 s sessions, 1 s graph) only while visible, graph stale-response guard on session change, 404 keeps the last graph, "stopped" after 10 s of failures; SSE adapter `streamEventToActions` handles snapshot and delta with `removed` edges, session id check on graph deltas, reconnect by the browser (Last-Event-ID is automatic), stream closed when hidden and reopened (with a fresh snapshot) when visible, reopened with the new `session` on selection change. Map contract used exactly (`create`, `setGraph`, `setSelection`, `setDim`, `setReducedMotion`, `setPresentation`, `fit`, `collapseAll`), extras feature-detected, stub if `AgentMap` is missing or `create` throws; empty graph passed instead of null.

Mutations (scratch copy, real files untouched): dim AND->OR, graph session guard removed, stopped threshold, graph poll without a session, X-Token header removed, search length cap, task length cap, session reset on select, workflow-agent de-duplication in the tree, SSE closed-fallback - all fail tests; survivors: visibility check in `schedule`, session card cap (both Low).

Checked:
- `node --test 'tests/js/*.test.mjs'`: 61 pass (map suites included). `/usr/bin/python3` and `python3` unittest: 249 tests each, OK.
- Served `/ /app.js /store.js /app.css /map.js` 200 with correct types from a fixture server on port 7430 (`--claude-dir` fixture, aud05 scratch); responses carry `Content-Security-Policy: default-src 'self'`, `nosniff`, `no-referrer`, `no-store`. Headless Chrome loaded the page with no CSP refusal in its log and rendered the shell (screenshot read); the fixture sessions are older than 24 h and not live, so the session list was empty - session, tree and detail rendering were therefore read from code and the unit tests, not seen live (the author reports a live check with 520 agents). Server and Chrome I started are stopped; the remaining python/bash mutation processes belong to the WP-04 auditor.
- Not checked: touch devices, screen reader behaviour, 390 px layout, the real `~/.claude`.

---

Confirmation audit - WP-05
Base: 273c03a + WP-05 files after the author's fixes (app.js, store.js, app.css; index.html unchanged)
Verdict: APPROVE

High:   none.
Medium: none.

Low:
- Wiring in app.js (the `blankDetail([...])` call and `onOrbitChange(on) { setOrbitButton(on); }`) is not covered by a test: removing either leaves all 69 JS tests green. The helper `blankDetail` itself is tested (removing its body fails a test). Cheap to cover with a source-text test in page.source.test.mjs.
- Console shows only the known `/favicon.ico` 403 (server-side follow-up, unchanged).

AUD-05 findings by name:
- Detail text kept in hidden nodes after deselect - fixed: `renderDetail` now calls `blankDetail` on d-name, d-stats, d-task, d-steps, d-result, d-msgs when nothing is selected; a session switch clears graph and selection, so it runs there too.
- Visibility check in `schedule` untested - fixed: mutation dropping it now fails a test. 200-card cap untested - fixed: mutation fails a test.
- 36 px touch targets - fixed: `@media (pointer: coarse)` raises `.btn .seg-btn .toggle .chip-attn .card-tasks-btn .input` to 48 px min-height and `.btn-sq` to 48 px width.
- Orbit button out of sync after the 60 s idle stop - fixed via map `onOrbitChange` (button text and aria-pressed set through one helper). Reduced motion still sets it off.
- `useStream` never retried, favicon 403, recycled-row focus: unchanged, accepted.
New code: `blankDetail` only touches textContent / replaceChildren, no markup; CSS change is CSS only; no new network use.

Checked:
- `node --test 'tests/js/*.test.mjs'`: 69 pass. `/usr/bin/python3` unittest: 249 OK.
- Real integrated page: fixtures generated with `--now`, server on 127.0.0.1:7431, headless Chrome driven over CDP, session demo-large (301 agents) restored from sessionStorage. Page loaded, token gone from the address bar (`/`), 3 session cards, tree 31 rows with 28 DOM buttons, header "monitor 13 MB", attention chip 4, detail panel empty, map fitted. Only console entries: the favicon 403. Screenshot: /private/tmp/claude-501/-Users-hainguyen-Documents-Project/55f9a716-4ea3-4028-97fa-913a52c6d93c/scratchpad/aud05/integrated.png. Server, Chrome and scratch profile stopped.
- Not checked: touch hardware, 390 px layout, a live (non-ended) session.
