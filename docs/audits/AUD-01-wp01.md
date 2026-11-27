Audit - WP-01
Files (bytes): pyproject.toml 693; CHANGELOG.md 995; scripts/measure.sh 2414 (74 lines); ai_agent_monitoring/__init__.py 110, __main__.py 150, cli.py 1942 (55), fsguard.py 4661 (124), model.py 3869 (137), server.py 10414 (267), static/index.html 361 (13); tests/__init__.py 201, support.py 1872, test_cli.py 7250, test_fixtures.py 9993, test_fsguard.py 8181, test_model.py 2313, test_server.py 13007, fixtures/make_fixtures.py 18941 (410), fixtures/FORMATS.md 5052.
Verdict: REQUEST CHANGES

High:   none.

Medium:
- ai_agent_monitoring/server.py:48,107-110,167 - no connection cap and no total request deadline. `SOCKET_TIMEOUT` (10 s) is a per-recv timeout, so a client that sends one byte every 4 s keeps its thread alive indefinitely (measured: still open after 24 s; theoretical ~8192 bytes x 9 s per header line, 32 KB per request). `ThreadingTCPServer` spawns an unbounded number of threads. Measured on 3.9: 2000 unauthenticated half-open connections took idle RSS from 5.5 MB to 37.7 MB (spec 7 hard limit: 25 MB steady). The connection is accepted before the Host/token checks, so any local process, or a web page opening connections to 127.0.0.1:<port>, can do it without the token. Server recovered once the connections were closed or timed out, and the loop did not spin at fd exhaustion (ulimit 256 tested). Fix: an absolute per-request deadline (e.g. 10 s total, checked between readline calls or via a monotonic timer that sets the socket timeout to the remaining time) and a small cap on concurrent handler threads (e.g. a BoundedSemaphore of 32-64; over the cap, close the socket at once). Add a trickle test and a cap test.
- docs (docs/10-decision-log.md, docs/work-packages/WP-01-skeleton.md:16-17, docs/15-product-spec.md section 7) - deviations 1 and 2 are not recorded anywhere. WP-01 still says `http.server.ThreadingHTTPServer` and `hmac.compare_digest`; no ADR explains the custom HTTP/1.1 handler, its limits (GET-only, one request per connection, request body never read) or the `_operator._compare_digest` import. A hand-written HTTP parser on a security boundary needs an ADR (trade-off: ~7 MB RAM vs. parser maintenance risk; later WPs for SSE/ETag/304 will build on it) and the WP text should be updated. Fix: add an ADR (or amend ADR-003) and update the WP approach lines.

Low:
- tests/test_server.py:SlowClientTests - overrides `RequestHandler.timeout` itself, so it passes with the production default removed (mutation `timeout = None` left all 76 tests green). Add `assertGreater(srv.SOCKET_TIMEOUT, 0)` / assert the class default. No test covers the slow trickle case (see Medium).
- ai_agent_monitoring/server.py:182-195 - auth runs before the method check, so POST without token gives 403 not 405. Judged acceptable and arguably better (reveals nothing before auth; WP acceptance says "POST -> 405", which the tests cover with a valid token). Spec 4.6 does not state the order; add one line there (the module docstring already does).
- ai_agent_monitoring/server.py:247 - HEAD gets 405 with an empty body (correct, but the only path through that branch); a `_short` of a path containing NUL/"?" logs as "/?" - cosmetic.
- tests/test_fsguard.py - case-insensitive APFS cases are covered for the `sessions` folder and `.key`/`messagingSock` names; `SESSIONS/41001.json` is allowed (correct, it is the same file) and `41001.JSON` is refused (stricter than the OS, fine). A "trailing dot/space" or Unicode-normalisation variant is not tested (not an APFS issue for these ASCII names).
- tests/fixtures/make_fixtures.py:236 - synthetic cwd `/Users/dev/projects/demo-*`; not a real path, no real names, emails or client names found (grepped for @, hainguyen, romulus, nssquare, Co-Authored). Acceptable. Invented `entrypoint`/`kind`/`status`/`nameSource`/`pidDomain` values (deviation 5) are declared in FORMATS.md "Not verified"; accepted. WP-02 must re-check them against the reader's real behaviour.
- `__pycache__` directories exist under ai_agent_monitoring/ and tests/ (not a repo yet; .gitignore covers them - confirm it contains `__pycache__/`).

Judgement of the declared deviations:
1. Custom HTTP handler: the parsing itself is sound. Verified live: request line cap 8192 (414), header line cap 8192 and count 64 and total 32 KB (431), obs-fold and whitespace in header names (400), absolute-form target (400), lowercase method (400), missing/duplicate/foreign/IPv6/userinfo Host (403 or 400), duplicate X-Token (403), duplicate `t` (first wins, fail closed if wrong), percent-encoded token accepted, invalid UTF-8 in token (403), `//`, `/%2e%2e/`, NUL, `/index.html` all 404 (only `/` is served; no static file serving, so no traversal surface), CL+TE and pipelined requests (one response, `Connection: close`, body never read, so no smuggling state), bare-LF accepted harmlessly. Security headers present on every response, including 400/403/404/405/414/431. Exceptions are contained (`handle_error` logs the class name only; bad input never killed the server). Bound to 127.0.0.1 only (test and code; `allow_reuse_address = False`). The gap is DoS resistance (Medium above) and the missing ADR. Accepted conditional on both fixes.
2. `_operator._compare_digest`: present on 3.9.6 and 3.14.7 (both run green); it is the same function `hmac` falls back to, with try/except fallback to `hmac.compare_digest`. Both compare bytes in constant time for equal length and leak only length (token length is public, 22). Behaviour identical for the inputs used (both are encoded to bytes first). Private-API risk is low and mitigated by the fallback; accepted.
3. Auth before method: accepted (see Low).
4. `--verbose`: logs `method path status` only; query string dropped before the path is stored, token masked if placed in the path, control characters replaced. test_cli verifies on 12 hostile requests that the token and "t=" never reach stderr or stdout. Mutation (log full target) fails the test. Accepted.
5. Invented fixture values: accepted, declared.

fsguard: sessions/*.key, messagingSock (any case, any folder), `../`, absolute outside paths, symlinks to outside, symlink to key file, a `.json` name symlinked to a `.key`, FIFOs, swapped-in symlink and inode swap are all refused; `SESSIONS/`, `.KEY`, `messagingSOCK`, `x/../` variants refused live. Mutations removing the sessions rule, the case-insensitivity, or the resolved-path check each fail tests.

Checked:
- Ran `/usr/bin/python3 -m unittest discover -s tests` (3.9.6): 76 tests OK. `python3 -m unittest discover -s tests` (3.14.7): 76 tests OK. 3.9 compatibility confirmed by that run; no 3.10+ syntax found by grep (match, walrus, `X | None`, builtin generics at runtime).
- Read all listed files plus CLAUDE.md, WP-01, spec 4.6/5/7, ADRs, audit checklist.
- Started the server on a generated fixture dir (ephemeral ports) and probed with raw sockets (23 request shapes), a 2000-connection flood, a byte-trickle connection and an fd-limit run (ulimit 256); all processes killed (pgrep clean).
- Mutation tests on a scratch copy: removing the token check, Host check, CSP header, loopback bind, fsguard sessions rule, its case-insensitivity, the resolved-path check, query logging, header-count limit, duplicate X-Token rule all fail tests; removing the default socket timeout does not (Low).
- No git usage, co-author lines or real data found. Never read the real ~/.claude.
- Not checked: idle RSS budget on 3.14 (ignored per instruction; 3.9 idle was 5.5 MB), `scripts/measure.sh` execution, `pip install`/console script `agentmon` (not installed), behaviour on a case-sensitive file system, Linux.

---

Confirmation audit - WP-01
Verdict: APPROVE

High:   none.
Medium: none.
Low:
- Under a flood of 32+ half-open connections, a legitimate request is refused (connection reset) until the flooder is cut at the 10 s deadline. This is the inherent trade-off of the cap (availability only, bounded in time, no token or data exposure, RSS stays flat). Accepted; worth one sentence in the spec 7 or the README later.
- An idle server probed after 23 raw requests read 12.8 MB RSS by `ps` at the start of my flood probe (thread stacks not yet returned), while `scripts/measure.sh` on a clean start gives 5.9 MB idle median and 9.3 MB peak under the 2000-connection flood (limit 25 MB). No action.

Earlier findings, by name:
- Medium 1 (deadline + connection cap): FIXED. server.py reads the head with an absolute `time.monotonic()` deadline (REQUEST_DEADLINE 10 s, `_read_head`), `process_request` closes at once over `MAX_CONNECTIONS` (32) without spawning a thread, the slot is released in `finally`, and sends use a 10 s `WRITE_TIMEOUT`. Re-ran: a one-byte-every-1.5 s trickle was cut at 12 s (send failed, connection reset) and the server answered 200 immediately after; the 2000-connection flood raised RSS only from 5-6 MB to 9.3 MB (`flood_rss.py` via `measure.sh`) against 37.7 MB before, and the server stayed healthy. Tests added: idle, trickle, flood-and-recover, default cap 32, default deadline 10 s pinned.
- Medium 2 (ADR/WP docs): FIXED. ADR-011 records the custom handler, its hard limits, auth-before-method and `_operator._compare_digest` with hmac fallback; ADR-010 records the budget basis; WP-01 Approach lines 16-17 now describe the real server and comparison; spec 4.6 "anything else" row states the check order and limits.
- Low 1 (timeout test): FIXED. Tests assert `request_deadline == 10.0` default and that the handler applies it; `test_operator_compare_digest_is_used` pins the function (and a subprocess test covers the hmac fallback).
- Low 2 (spec auth order): FIXED (spec 4.6 row: Host, token, method, path; no-token non-GET is 403).

New items checked:
- `scripts/flood_rss.py`: needs no token, closes all sockets in `finally`, raises its own fd limit within the hard limit, prints a single number; no secrets on argv. `measure.sh` extracts the port from the one printed line without echoing the token, kills the server in `cleanup`, enforces idle 12 MB and flood 25 MB only on /usr/bin/python3 (ADR-010), and checks the server is still alive after the flood. Ran it: idle 5.9 MB, flood peak 9.3 MB, exit 0.
- `_compare_digest` fallback: import is guarded by `except ImportError` to `hmac.compare_digest`; both Pythons run green with `_operator` in use.
- Parser rewrite (recv-based): re-ran the 23-request probe set; results identical to the first audit (400 abs-form/obs-fold/lowercase method, 403 foreign/duplicate/IPv6/userinfo Host and bad tokens, 404 for odd paths, CSP and the other security headers on every response). 414 (request line over 8192, with or without newline), 431 (header line, count, total bytes) and 400 (EOF before blank line) are covered by tests and the code paths read correctly; bodies are never read, one request per connection.
- Both suites: `/usr/bin/python3` 3.9.6 and `python3` 3.14.7, 83 tests each, OK.
- All processes I started are killed (pgrep clean). Never read the real ~/.claude. No code or docs changed other than this record.
