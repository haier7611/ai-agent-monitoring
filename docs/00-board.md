# Board

**State:** spec approved 27 Nov 2026 ("go ahead"); building v1.

## Now
- WP-02 Session discovery - audited (AUD-02 APPROVE) - owner to test + commit

## Next
- WP-03 Agent graph

## Later
- WP-03 to fix (AUD-02 Lows): ended sessions show the raw project folder name (full path) instead of the last path part; symlinked <sessionId> folder followed in the idle walk; ended sessions serve their dead pid; scan lock untested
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
- 2026-11-27 WP-01 Skeleton - AUD-01 - commit fa05e08 (repo haier7611/ai-agent-monitoring, private)
- 2026-11-27 Spec, decision log, WP plan drafted; spec + WP-01..07 approved by owner
