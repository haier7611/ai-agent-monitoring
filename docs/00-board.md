# Board

**State:** spec approved 27 Nov 2026 ("go ahead"); building v1.

## Now
- WP-04/05/06 Live stream, page, star map - audited (AUD-04/05/06 + confirmations APPROVE) - owner to test + commit as one

## Next
- WP-07 Release

## Later
- WP-07: favicon request returns 403 (one console error per load)
- WP-07: fit leaves direct agents squeezed and clips right-hand cluster labels (AUD-05 confirmation)
- WP-07: untested wiring - app.js blankDetail/onOrbitChange, map hasOwn + bad-frame guard, scan-retry interval (AUD-04/05/06 Lows)
- Full scan under the hub lock on each stream connect - known cost (AUD-04)
- Typed prompt quoting a task-notification can mark an agent failed in the owner's own view - source: AUD-03 Low, accepted
- Connection cap trade-off: 32+ half-open local connections block real requests for up to 10 s - source: AUD-01 confirmation Low
- Fixture entrypoint/status values are invented - WP-02 must verify against real files - source: AUD-01
- Other devices (OpenTelemetry collector) - ADR-002
- Provider log adapters (Codex, Copilot, Gemini) - ADR-003
- 5 h usage gauge - ADR-005
- Token totals per project per day, history
- Concurrent Opus/Fable agent gauge

## Before public release
- [ ] README with measured RSS figures
- [ ] Fixtures contain no client data, names, employers or emails
- [ ] Protected main branch on the owner's repo

## Risks
- Claude Code changes its internal file formats - map breaks silently - lead - tolerant parser, "unrecognised format" note, fixtures tagged with version
- Python 3.9 (system) is end-of-life - may lose stdlib fixes - lead - test on 3.9 and latest
- Transcripts hold client data - leak via the page or logs - lead - 127.0.0.1 + token + Host, no detail text stored or logged, security audit on WP-01/03/04
- Mac already under memory pressure from idle sessions - monitor adds load - lead - client-gated work, budget checked in WP-07

## Done
- 2026-11-27 WP-03 Agent graph - AUD-03 - commit 273c03a
- 2026-11-27 WP-02 Session discovery - AUD-02 - commit 6122bb2
- 2026-11-27 WP-01 Skeleton - AUD-01 - commit fa05e08 (repo haier7611/ai-agent-monitoring, private)
- 2026-11-27 Spec, decision log, WP plan drafted; spec + WP-01..07 approved by owner
