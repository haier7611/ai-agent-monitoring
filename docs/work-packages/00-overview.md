# Work packages - overview

Every item, its dependencies and the gate it has passed. The board points at the active rows. Gate here is "Audited" then "Committed" (by the owner, ADR-001) instead of "Merged".

Status values: Designed / Approved / Building / Audited / Committed / Deferred. "Approved" = owner sign-off.

| WP | Title | Depends on | Designed | Approved | Built | Audited | Committed | Status |
| --- | --- | --- | :-: | :-: | :-: | :-: | :-: | --- |
| WP-01 | Skeleton: package, `agentmon` command, local server, token/Host check, synthetic fixtures, test runner, `scripts/measure.sh` | - | ✓ | ✓ | ✓ | ✓ AUD-01 | ✓ fa05e08 | Committed |
| WP-02 | Session discovery: sessions/*.json, `ps` tree RAM, idle, background tasks, other-tool cards | WP-01 | ✓ | ✓ | ✓ | ✓ AUD-02 | ✓ 6122bb2 | Committed |
| WP-03 | Agent graph: incremental readers, direct + workflow + nested agents, statuses, tokens, edges | WP-01 | ✓ | ✓ | ✓ | ✓ AUD-03 | ✓ 273c03a | Committed |
| WP-04 | Live stream: SSE snapshot + deltas, client-gated polling, idle shutdown, `/api/agent` detail | WP-02, WP-03 | ✓ | ✓ | ✓ | ✓ AUD-04 | ✓ ed809f1 | Committed |
| WP-05 | Page shell: three columns, session list, tree, detail, filters, search, presentation mode | WP-04 | ✓ | ✓ | ✓ | ✓ AUD-05 | ✓ ed809f1 | Committed |
| WP-06 | Star map: Canvas2D layers, projection, layout, clusters, labels, edges, navigation, reduced motion | WP-05 | ✓ | ✓ | ✓ | ✓ AUD-06 | ✓ ed809f1 | Committed (3D look superseded by WP-08) |
| WP-07 | Release: one-line install (ADR-017), release script, README, CI, measured budget + soak | WP-08..12 | ✓ | ✓ | ✓ | ✓ AUD-07 | - | Audited - awaiting owner commit |
| WP-08 | Flat 2D map (ADR-012) | WP-06 | ✓ | ✓ | ✓ | ✓ AUD-08 | - | Audited - awaiting owner commit |
| WP-09 | Service mode: fixed port, saved token, `agentmon url`, `/api/health` (ADR-013) | WP-04 | ✓ | ✓ | ✓ | ✓ AUD-09 | - | Audited - awaiting owner commit |
| WP-11 | Session titles like the Claude sidebar (ADR-015) | WP-02, WP-03, WP-08 | ✓ | ✓ | ✓ | ✓ AUD-11 | - | Audited - awaiting owner commit |
| WP-12 | Logo: menu bar icon, app icon, favicon, README trademark note (ADR-016) | WP-10, WP-11 | ✓ | ✓ | ✓ | ✓ AUD-12 | - | Audited - awaiting owner commit |
| WP-10 | Menu bar app, Swift, starts at login (ADR-013) | WP-09 contract | ✓ | ✓ | ✓ | ✓ AUD-10 | - | Audited - awaiting owner commit |

```mermaid
graph TD
  WP01["WP-01 Skeleton"] --> WP02["WP-02 Sessions"]
  WP01 --> WP03["WP-03 Agent graph"]
  WP02 --> WP04["WP-04 Live stream"]
  WP03 --> WP04
  WP04 --> WP05["WP-05 Page shell"]
  WP05 --> WP06["WP-06 Star map"]
  WP06 --> WP07["WP-07 Release"]
```

Chains: WP-03 is the hardest and riskiest (file formats, scale); WP-02 and WP-03 can be built one after the other quickly since only one item is in the working tree at a time. Per-item WP files are written when each item is briefed.
