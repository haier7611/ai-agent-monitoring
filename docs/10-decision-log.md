# Decision log

Append-only. A later ADR overrides an earlier one; a change to a decision is appended under that ADR with its date. Quote the owner's words where they decided.

### ADR-001 Adopt the lead dev workflow, with owner commits - **Accepted (owner, 2026-11-27)**

- **Decision**: spec first; one author agent and one separate auditor per work package; nothing is handed to the owner without an approving audit on the exact files. Adapted gate: agents never commit, push or open PRs. The author writes to the working tree, the auditor records `docs/audits/AUD-NN-wpNN.md` with `Verdict: APPROVE`, the lead runs the tests, then the owner reviews and commits under his own name. `scripts/safemerge.sh` is not used until the owner's GitHub repo and CI exist.
- **Owner**: "the code will be commit by me" (26 Nov); "go ahead with python" (27 Nov).
- **Consequences**: one work package in the working tree at a time; no AI co-author lines (ADR-007).
- **2026-11-27 update (owner)**: "i will test on local and push manually to my personal github". Hand-over to the owner = audited files + lead's test run + a local test checklist; the owner tests, commits and pushes. CI added in WP-07 runs on the owner's repo after push.

### ADR-002 Local only, no Claude account login - **Accepted (owner, 2026-11-26)**

- **Context**: no documented API lists sessions across an account; using claude.ai login or session tokens in a third-party app breaches Anthropic's terms.
- **Decision**: read local files on this Mac only. Other devices go to the backlog (hybrid OpenTelemetry collector design in PLAN.md).
- **Owner**: "keep it on local for now, we will plan the other device as backlog".

### ADR-003 Lightness beats features - **Accepted (owner, 2026-11-27)**

- **Decision**: least RAM and CPU is the main goal. Cut from v1: other-provider log adapters (process-name cards only), other devices, background star field, anything that adds polling or memory. No work at all with no browser connected.
- **Owner**: "our main purpose is make it light and comsume least RAM"; "we plan to use as least RAM as need as follow the monitoring concept" (26 Nov).

### ADR-004 No notifications - **Accepted (owner, 2026-11-27)**

- **Options**: A macOS notifications in v1 (user-advocate review) / B none.
- **Decision**: B. No alerts, sounds or push of any kind.
- **Owner**: "dont need any notification".

### ADR-005 Build our own rather than extend claude-session-dashboard - **Accepted (owner, 2026-11-27)**

- **Decision**: existing dashboards cover session history; this project only monitors live agents.
- **Owner**: "they mainly pull data from git as well, our one only monitor agent".
- **Also**: the 5 h usage gauge is left out of v1 (adds a data source; revisit only if it costs no polling).

### ADR-006 Python standard library - **Accepted (owner, 2026-11-27)**

- **Options**: A Python stdlib (measured 6-9 MB idle, runs on the macOS system Python, no install) / B Go (single binary, similar RAM, needs a build and release pipeline).
- **Decision**: A. Python 3.9+ compatible, no third-party runtime packages. Front end is hand-written HTML/CSS/JS with Canvas2D, no framework, no CDN.
- **Owner**: "go ahead with python".

### ADR-007 MIT licence, owner commits - **Accepted (owner, 2026-11-26/27)**

- **Decision**: MIT, copyright "Hai Nguyen". Owner commits all code; no AI co-author lines.
- **Owner**: "use it as open source with license, and the code will be commit by me"; "license on MIT".

### ADR-008 Name and command - **Accepted (owner name 2026-11-27; command is a lead call, reversible)**

- **Decision**: product name **AI Agent Monitoring**; proposed repo slug `ai-agent-monitoring` (free on PyPI on 27 Nov); Python package `ai_agent_monitoring`; terminal command `agentmon` (short to type). "Claude" kept out of the name (trademark); README says "for Claude Code".
- **Owner**: "name AI agent monitoring".

### ADR-009 Map design for 300-500 agents - **Accepted (lead, from design review 2026-11-26; owner chose 3D starlight)**

- **Decision**: 3D starlight map opening near-flat, orbit opt-in; phase-column layout, append-only; clusters over 8 agents; 12-label budget; selective edges; synced tree with "Needs attention"; Canvas2D two layers; animation only while something works and is visible. Details in spec 4.4 and PLAN.md "Design review".

### ADR-010 RAM budget measured on the system Python - **Accepted (owner, 2026-11-27)**

- **Context**: WP-01 idle RSS: 5-9 MB on /usr/bin/python3 3.9.6, 10-20 MB on Python 3.14 (bare 3.14 interpreter alone 9-15 MB).
- **Options**: A budget on the system Python 3.9, others reported / B raise to 16 MB for all / C keep 12 MB for all.
- **Decision**: A. `scripts/measure.sh` enforces the spec 7 limits on /usr/bin/python3; other interpreters are reported, not failed.
- **Owner**: "go ahead" (on the recommended option A).

### ADR-011 Own minimal HTTP server instead of http.server - **Accepted (lead, 2026-11-27; reversible)**

- **Context**: WP-01 measured `http.server` at about 19 MB idle vs about 5-9 MB for a small GET-only handler on `socketserver` (ADR-003 lightness first).
- **Options**: A `http.server` (well-tested, heavier) / B own GET-only HTTP/1.1 handler, one request per connection (light, more code to secure).
- **Decision**: B, with hard limits: request-line and header size/count caps, per-request absolute deadline, cap on concurrent connections, auth checked before method (no-token POST -> 403). Token compared with `_operator._compare_digest` (the C function `hmac.compare_digest` re-exports) to avoid loading OpenSSL; a test pins its presence on each supported Python, falling back to `hmac.compare_digest` if it ever disappears.
- **Consequences**: every change to `server.py` gets the security section of the audit (AUD-01 Medium 2).

<!-- Template:
### ADR-NNN [Title] - **Proposed | Accepted (owner, YYYY-MM-DD) | Superseded by ADR-NNN**

- **Context**: what problem, what evidence.
- **Options**: A / B / C with trade-offs (short).
- **Decision**: what was chosen, and what was rejected.
- **Owner**: "their words".
- **Consequences**: what gets built, what changes, follow-ups.
-->
