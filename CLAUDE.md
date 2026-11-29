# AI Agent Monitoring - agent instructions

A tiny, local, read-only monitor for Claude Code sessions on one Mac: lists sessions (RAM, idle, background tasks) and shows a live flat 2D map (ADR-012) of every agent in the chosen session, including workflow agents. Main goal: least RAM and CPU (ADR-003). Open source, MIT.

This repo follows the **lead dev workflow** (skill `lead-dev-workflow`, repo `haier7611/dev-harness`).

## Read before coding

- **docs/00-board.md - read FIRST.** Now / Next / Later / Done. Only work on the item the lead gave you; report anything else as a follow-up in your PR.
- **docs/work-packages/00-overview.md - the whole plan** (multi-item projects). Every item, its dependencies, and which gate (Designed/Approved/Built/Audited/Merged) it has passed; one `WP-NN-slug.md` per item holds the scope, approach, acceptance criteria and test plan for yours.
- **docs/15-product-spec.md - the product as built and decided.** No feature work without a spec; every behaviour change updates it in the same PR.
- docs/10-decision-log.md - decisions (ADRs); append-only, later ADRs override earlier ones.
- docs/audits/ - durable audit records (AUD-NN) if the project keeps them; the merge gate is the PR comment, these are the archive.
- PLAN.md - background research, design review, backlog.

## Stack

Python 3.9+ standard library only (no third-party runtime packages). Menu bar app (`menubar/`, ADR-013): Swift + AppKit/ServiceManagement only, built with `scripts/build_menubar.sh`. Front end: hand-written HTML/CSS/JS, Canvas2D, no framework, no CDN, no external fonts. No database, no network calls.

## Commands

- run: `python3 -m ai_agent_monitoring` (installed command `agentmon`) | test: `python3 -m unittest discover -s tests` | budget: `scripts/measure.sh`
- dev only (front end): `node --test 'tests/js/*.test.mjs'` - Node is never a runtime dependency
- real data (counts only, the one allowed reader of ~/.claude): `/usr/bin/python3 scripts/real_check.py`
- agents: `.claude/agents/author.md`, `auditor.md`; guards in `.claude/settings.json` + `.claude/hooks/` (ADR-014)

## Hard rules

1. Only change the paths your item needs. Shared paths (`docs/15-product-spec.md`, `ai_agent_monitoring/model.py`) change only when your item says so.
2. **Agents never commit, push, open PRs or add co-author lines.** The owner commits (ADR-001). Nothing is handed over without a separate auditor's `docs/audits/AUD-NN-wpNN.md` with `Verdict: APPROVE` on the exact files, plus the test suite green. Security section for anything touching the server, file reading or served data.
3. **Spec first**: no feature without a spec section; behaviour changes update the spec, rules doc and diagrams in the same PR.
4. Access rules are enforced on the server, never only in the UI.
5. Never commit secrets or .env files; never put secrets on a command line or in logs.
6. Shared machines: check a stack is yours before starting, stopping or resetting it; never destroy data without a backup.
7. Never open `~/.claude/sessions/*.key` or `messagingSock`. Never store, log or write to disk prompt/result/message/step text. No work while no client is connected. Bind 127.0.0.1 only.
8. Test fixtures are synthetic: no real client data, names, employers or emails. Never point tests at the real `~/.claude`.
9. Every change states its RAM impact (measured). Spec 7 figures are reported targets, not hard limits (ADR-018), but lightness stays the main goal: call out any clear increase.

## Conventions

- Hand-over note (instead of a PR): item, files changed, tests added, measured RSS, follow-ups, known gaps. Suggested conventional commit message for the owner.
- Copy: British English, plain words, "-" not em dashes. English only.
- Accessibility: real buttons/labels, touch targets >= 48 px, WCAG AA contrast.

## Definition of done

Spec and acceptance criteria met; tests for the logic and the failure paths; lint, typecheck, format and tests green; audited; checked on a real stack (and a real device for mobile); docs updated.
