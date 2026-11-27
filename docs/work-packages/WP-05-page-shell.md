# WP-05 - Page shell

**Status:** Built, awaiting audit (in parallel with WP-04 and WP-06) &nbsp;|&nbsp; **Depends on:** WP-02, WP-03 (data), WP-04 (stream, hooked up at the end) &nbsp;|&nbsp; **ADR:** ADR-003, 009 &nbsp;|&nbsp; **Audit:** -

## Goal

The page around the map (spec 4.1-4.3, 4.5): dark three-column layout, header, session list, agent tree, detail panel, filters, search and presentation mode, fed by a small data store.

## Scope

- **In (files owned):** `ai_agent_monitoring/static/index.html`, `static/app.css`, `static/app.js`, `static/store.js`; dev-only JS unit tests under `tests/js/` run with `node --test` (Node is a dev tool only, never a runtime dependency); a Python test that the page references only same-origin assets.
- **Out:** `static/map.js` (WP-06 - use its interface below; until it exists, `app.js` must work with a stub that draws nothing); any Python server change (WP-04 adds the routes for `/app.css`, `/app.js`, `/store.js`, `/map.js`).

## Approach

- No framework, no build step, no external fonts or CDN (CSP `default-src 'self'`; no inline scripts or styles - use classes and `element.style` from JS only where needed).
- `store.js`: holds sessions, the selected session's graph, selection, filter, search, presentation mode; applies `snapshot` / `delta` events; emits change notifications. Data source: polling `/api/sessions` and `/api/graph` with ETag every 5 s / 1 s while the tab is visible (spec 4.6 fallback), and SSE `/api/stream` once WP-04 lands (event shapes in spec 4.6 as WP-04 updates it - keep the adapter in one function so the switch is small).
- Token: read `t` from the page URL once, send as `X-Token` header on fetch (EventSource uses `?t=`), then remove it from the address bar with `history.replaceState`.
- Tree: virtualised list (only visible rows in the DOM), pinned "Needs attention" group, expand workflows to phases and agents; synced selection with the map.
- Detail: fetch `/api/agent` on select, drop the text on deselect; presentation mode shows "hidden" for task/result/message/step text everywhere; remembered in `localStorage` (wrapped in try/catch).
- Look: follow the mockup v2 (dark ground #070B16, panels #0B1122, neutral grey chrome, model colours only for models with a text label). Stack columns below 1100 px.
- Keyboard and accessibility per spec 4.4/7 for the parts in this WP (tree, filters, search "/", Esc).

## Map interface (contract with WP-06)

`map.js` exports (as a global `AgentMap` or ES module - WP-05 and WP-06 both use `<script type="module">`):
```
const map = AgentMap.create(canvasElement, { onSelect(agentId|null), onHover(agentId|null) })
map.setGraph(graph)            // the /api/graph JSON (agents, edges, workflows) - called on every change
map.setSelection(agentId|null) // highlight + fly
map.setDim(predicate|null)     // filters/search: agents for which predicate(agent) is false are dimmed
map.setReducedMotion(bool)
map.setPresentation(bool)      // hide message summaries on edges
map.fit(); map.collapseAll(); map.destroy()
```

## Acceptance criteria

- [x] Page loads with no external requests and no CSP violations (headless Chrome via CDP, real server + fixtures: only same-origin requests; the one console error is the browser's own `/favicon.ico` getting 403 - server-side, see As built).
- [x] Session list shows spec 4.3 fields, sort recent/RAM, filter idle over 1 h, idle-over-1-h header line, other-tool cards, empty state.
- [x] Tree: Needs attention pinned, workflows expand, virtualised (DOM rows bounded with 500 agents), click selects. Headless check: 520-agent workflow expanded = 535 rows, 28-34 row buttons in the DOM at any scroll position.
- [x] Detail fetched on demand, dropped on deselect; presentation mode hides all text and is remembered (not fetched at all while on).
- [x] Filters and search dim (via `map.setDim` and in the tree), never hide.
- [x] Token removed from the address bar after load (kept in `sessionStorage` for reloads).
- [x] Page idle CPU ~0 when nothing changes (no timers running while the tab is hidden) - unit-tested with a fake clock/visibility; streaming uses no page timers at all. Not measured with a profiler; the map's own loop is WP-06.
- [x] JS unit tests (store reducers, tree flattening, attention list, search, data source) pass with `node --test 'tests/js/*.test.mjs'`.

## Test plan

`node --test tests/js/` for store/tree logic; Python test for same-origin assets; lead checks in headless Chrome against a fixture server (screenshot at 1440 and 390 px wide) and against the real `~/.claude`.

## As built

- **Loading:** `<script src="/map.js">` (classic, sets `globalThis.AgentMap`) then `<script type="module" src="/app.js">` importing `./store.js`. `app.js` uses the stub map if `AgentMap` is missing or `create` throws.
- **Data:** `useStream` is on: `/api/stream` (WP-04) with `streamEventToActions` as the one adapter; on a closed stream it falls back to ETag polling. Checked live against WP-04's server: snapshot + deltas, `monitor.rssKB` shown.
- **Map extras:** page buttons for `zoomIn`, `zoomOut`, `toggleOrbit` (hidden if the map lacks them), `expand(wfId)` when the tree opens a workflow, `collapseAll` also closes the tree's workflows. The Orbit button follows the map's optional `onOrbitChange(bool)` callback (button, Space, 60 s idle stop, reduced motion, session change).
- **Selection of a workflow** (tree row) passes the workflow id to `map.setSelection`; the map ignores ids it does not know.
- **Session auto-open:** last session of this tab, else the most recent live one (spec 4.3 "Opening").
- **Follow-ups (not WP-05):** server answers `/favicon.ico` with 403 (browser asks for it on every load; a 404/204 would avoid the console error; a `data:` icon would break the CSP). Focus inside the tree is on recycled row buttons, so after scrolling with the mouse a focused button can show another row (keyboard navigation itself refocuses correctly).
- **AUD-05 fixes:** detail text nodes are emptied (not just hidden) on deselect and session switch (`blankDetail`, headless-checked); buttons and the search box are 48 px tall under `pointer: coarse`, compact on desktop; tests added for the hidden-tab check in `schedule` (poll in flight when the tab hides re-arms no timer - fails if the check is removed) and the 200-card cap.
- **RAM:** browser only, no backend change. DOM bounded: <= 200 session cards, tree rows = visible window + 12.

## Docs

Spec 4.1-4.3, 4.5 if anything differs; CHANGELOG; this file's ticks; CLAUDE.md "Commands" gets the `node --test` line (dev only).
