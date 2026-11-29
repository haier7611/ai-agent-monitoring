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
### ADR-012 Flat 2D map replaces the 3D starlight map - **Accepted (owner, 2026-11-28)**

- **Context**: after using v1 the owner wants a simpler map.
- **Options**: A flat 2D left-to-right flow / B tree list only / C keep the layout, drop 3D only.
- **Decision**: A. Plain dots coloured by model family, straight lines, labels; scroll zoom + drag pan only; no 3D camera, rays, twinkle, orbit or flights; a small pulse on working agents is the only motion. Keeps the append-only layout, workflow phase columns, clusters, label budget and selective edges (ADR-009 otherwise stands).
- **Owner**: "i think we need to back to basic design for agent mapping" - chose "Flat 2D flow".

### ADR-013 Menu bar app that starts with the Mac - **Accepted (owner, 2026-11-28)**

- **Context**: the owner does not want to start the monitor after every restart, and wants it to behave like Stats (mac-stats.com): an icon in the menu bar with a native drop-down like the macOS battery menu.
- **Options**: A small native Swift menu bar app that starts the Python monitor and shows a summary / B background LaunchAgent only, no icon / C full native rewrite.
- **Decision**: A. A Swift AppKit menu bar app (`NSStatusItem` + native `NSMenu`), registered as a login item (`SMAppService`), launches the bundled Python monitor in service mode as its child and restarts it if it dies. The dashboard stays in the browser. This is the one exception to ADR-006 (stdlib Python only): the menu bar app is Swift with system frameworks only, no third-party packages; the monitor stays Python stdlib.
- **Service mode**: fixed port 7311; the access code is created once and kept in `~/Library/Application Support/AI Agent Monitoring/token` (folder 0700, file 0600), so a bookmark keeps working after restarts; `agentmon url` prints the link.
- **Owner**: "make it run as service, so everything laptop reset, i dont need to run it again"; "can we do something like stats service on github that will run with device?"; screenshot of the battery menu "like this"; "https://mac-stats.com".
- **Consequences**: the menu app polls `/api/sessions` every 15 s, so the "no work with no client" rule now means "only the light session scan while just the menu app is connected" (spec 7). RAM of the menu app is measured and published; target <= 25 MB.

### ADR-014 Agent definitions, enforced guards and a real-data check - **Accepted (owner, 2026-11-28)**

- **Context**: Fable review of the WP-01..06 build (27 Nov): rules retyped in every brief; prose rules failed once (privacy slip); four real-data bugs reached APPROVE because nobody but the lead could look at real data.
- **Options**: A try on this project first / B put into the dev-harness starter now / C written guide only.
- **Decision**: A. `.claude/agents/author.md` (Opus) and `auditor.md` (Sonnet, no Edit tool) hold the standing rules; `.claude/settings.json` denies `git commit`/`git push` and reads of Claude Code transcripts, session files and the service token; a PreToolUse hook blocks shell commands touching `.claude/projects`, `.claude/sessions` or the token folder, except `scripts/real_check.py`; a SubagentStop hook warns about leftover monitor processes. `scripts/real_check.py` prints counts only and fails on spec invariants (one main per graph, main never waiting, known enums, no orphans, <=5% unknown family). Low-only fixes need no confirmation audit.
- **Owner**: "A please".
- **Consequences**: these rules also apply to the owner's own Claude sessions in this folder (committing stays a terminal action). Copy into dev-harness once proven. Item 5 (agent commits on worktree branches) not decided.

### ADR-015 Show sessions by their Claude title - **Accepted (owner, 2026-11-28)**

- **Context**: the owner wants sessions named like the Claude Code sidebar (screenshot), not by project folder.
- **Decision**: title = latest custom-title > session file `name` > latest ai-title > project name (WP-11 rules). Read with a bounded 64 KB transcript tail only when the file changed; this relaxes the WP-02 "stat-only discovery" rule for this one field. Presentation mode hides titles, because titles can name clients.
- **Owner**: "can I see the name of main agent like this" (screenshot of the Claude sidebar).

### ADR-016 Logo: Ring, adjusted away from look-alikes; logo not under MIT - **Accepted (owner "go ahead" on the lead's recommendation, 2026-11-28)**

- **Context**: six original logo options (canvas https://claude.ai/artifact/26FCBsvSWarWtoX91kgXub). Similarity check: four equal coloured arcs resemble the CentOS logo; three equal arcs resemble Elo. The menu bar currently uses an Apple SF Symbol, which Apple's terms do not allow as a logo/brand mark.
- **Decision**: option 4 Ring, redrawn: three arcs of unequal length (progress), white and grey with one teal "running" arc, a short faint arc, white centre node; menu bar version is one-colour template (three unequal arcs + node). Masters in `assets/logo.svg` and `assets/logo-template.svg`. Replace the SF Symbol in the menu bar, add the browser favicon and the app icon. Option A: code stays MIT; the name and logo are not licensed for other products (README "Trademarks" note).
- **Owner**: "go ahead" (after "please also check the design icon license, to make sure not dont conflit with other").
- **Consequences**: WP-12. Not a legal clearance; a register search is needed only if the owner ever files a trademark.
- **2026-11-28 change (owner)**: "number 3" - the logo is option 3 **Pipeline** instead of Ring: phase columns narrowing to one white node (four columns-dots teal/lime, two violet, one white; dotted handover lines). Menu bar template: four solid dots reading as an arrow. No close look-alike found in the similarity check. Masters in assets/ replaced; the trademark note (option A) stands.

### ADR-017 One-line install from a GitHub Release - **Accepted (owner, 2026-11-28)**

- **Options**: A `curl -fsSL .../install.sh | bash` downloading a ready-built app from a GitHub Release with SHA-256 check / B Homebrew cask in a personal tap / C build from source.
- **Decision**: A now (WP-07). B and Apple signing/notarisation later, before wide sharing. The owner makes the repo public and publishes releases himself; agents only prepare `install.sh`, `uninstall.sh`, `scripts/release.sh` and the README.
- **Owner**: "go a head".
- **Consequences**: requires the Command Line Tools (for /usr/bin/python3); the script detects and starts Apple's installer. Ad-hoc signed app: a curl download carries no quarantine flag, so it opens normally.

### ADR-018 Memory figures reported, not enforced - **Accepted (owner, 2026-11-28)**

- **Context**: measured on a busy Mac: monitor idle 6-13 MB, up to 17 MB after use (old limits 12/16 MB, sometimes exceeded by a few hundred KB); menu app 11-16 MB Activity Monitor "Memory" (phys_footprint), RSS 27-59 MB, no growth over a 60-min soak.
- **Options**: A realistic limits (menu 20 MB footprint, monitor 14/20/25 MB) / B keep tight and trim / C report only.
- **Decision**: C. `scripts/measure.sh` and the soak print and record the figures and never fail on them; the README publishes the measured table (Activity Monitor "Memory" first, RSS second). Lightness stays the main goal (ADR-003): a change that clearly raises memory is still called out in its hand-over and audit. Overrides the hard-limit wording in ADR-010 and spec 7.
- **Owner**: "Report only, no limits".

### ADR-NNN [Title] - **Proposed | Accepted (owner, YYYY-MM-DD) | Superseded by ADR-NNN**

- **Context**: what problem, what evidence.
- **Options**: A / B / C with trade-offs (short).
- **Decision**: what was chosen, and what was rejected.
- **Owner**: "their words".
- **Consequences**: what gets built, what changes, follow-ups.
-->
