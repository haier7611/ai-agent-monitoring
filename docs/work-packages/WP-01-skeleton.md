# WP-01 - Skeleton

**Status:** Approved &nbsp;|&nbsp; **Depends on:** - &nbsp;|&nbsp; **ADR:** ADR-001, 003, 006, 007, 008 &nbsp;|&nbsp; **Audit:** -

## Goal

A runnable, installable, empty-but-secure base: `agentmon` starts a local server that only the holder of the per-run token can reach, plus the synthetic fixtures, test runner and RAM measurement every later item builds on.

## Scope

- **In:** `pyproject.toml` (no runtime deps, `requires-python >=3.9`, console script `agentmon`); package `ai_agent_monitoring/` with `__main__.py`, `cli.py`, `server.py`, `fsguard.py`, `model.py` (dataclasses from spec 5.2), `static/index.html` placeholder; `tests/` with `fixtures/make_fixtures.py`; `scripts/measure.sh`; CHANGELOG line.
- **Out:** reading sessions, `ps`, agent parsing, SSE, real UI (WP-02..06). README (WP-07).

## Approach

- Own minimal GET-only HTTP/1.1 server on `socketserver` (ADR-011; `http.server` measured ~19 MB), bind `127.0.0.1`, port 7311 or next free (try 20), `--port` and `--claude-dir` (default `~/.claude`) options. Prints exactly one line: `AI Agent Monitoring: http://127.0.0.1:<port>/?t=<token>`.
- Token: `secrets.token_urlsafe(16)`, accepted from `?t=` or `X-Token`, compared with `_operator._compare_digest` (ADR-011). Host must be `127.0.0.1:<port>` or `localhost:<port>`. Fail closed: 403 JSON error. Non-GET 405, unknown path 404.
- Headers on every response: `Content-Security-Policy: default-src 'self'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`. No CORS headers. Access log lines must not contain the token or query strings.
- `fsguard`: single place that decides which paths under `--claude-dir` may be opened; refuses anything in `sessions/` except `<digits>.json`, and anything outside `--claude-dir`.
- Fixtures: deterministic generator writing a `~/.claude`-shaped tree into a temp dir (small session, 300-agent session with workflows, a journal with multi-MB `result` lines, a dead-pid session, canary `*.key` + `messagingSock` files). Formats mirror the real ones (key names and nesting), content is invented.
- `scripts/measure.sh`: starts the server on a fixture dir, waits, prints RSS in MB, exits non-zero above the spec 7 idle limit (12 MB).

## Acceptance criteria

- [x] `python3 -m ai_agent_monitoring` and installed `agentmon` start on `/usr/bin/python3` (3.9) and Python 3.14, no third-party packages.
- [x] Listens on 127.0.0.1 only; missing/wrong token -> 403; foreign Host (e.g. `evil.com:7311`) -> 403; POST -> 405; unknown path -> 404; valid -> 200 with the security headers.
- [x] Port in use -> next free port; the printed line shows the real port.
- [x] Token never appears in log output.
- [x] `fsguard` refuses `sessions/*.key`, `sessions/messagingSock`, `../` escapes and symlinks pointing outside.
- [x] Fixture generator is deterministic (same bytes twice) and produces the shapes listed above.
- [x] Idle RSS measured and under 12 MB on /usr/bin/python3 (ADR-010); other Pythons reported only.

## Test plan

Unit: token/Host checks, fsguard rules, port fallback, fixture determinism. Integration: real server on an ephemeral port hit with `http.client`. Run the suite on both Pythons.

## Docs to update

CHANGELOG (Added), this file's ticks, spec only if a behaviour here differs (say so in the hand-over).
