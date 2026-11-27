# Test strategy

One page. What we test, at which level, and the bar the auditor enforces. Tier-1: every project has this from the start. Update it when the shape of testing changes, not per feature.

## Levels

- **Unit** - pure logic (business rules, calculations), fast, no I/O. Lives next to the code; the single source of truth for rules gets the heaviest unit coverage.
- **Integration** - against a real temporary `~/.claude`-shaped folder and a real local server, not mocks. Proves the pieces actually talk.
- **End-to-end** - the few critical user journeys only, on a real stack. Not every screen.

## What must have a test

- Every business rule in the spec / rules doc.
- Every acceptance-checklist item in the spec.
- Every bug fix: write the failing regression test first, then the fix.

## The quality bar (auditor enforces this)

- Suite is green on Python 3.9 and the latest 3.x: `python3 -m unittest discover -s tests`, no skipped tests handed over.
- RAM budget (spec 7) checked with `scripts/measure.sh` on the synthetic 300-agent fixture for any change to reading, state or transport.
- Security tests: token/Host rejection, no opens of `*.key`/`messagingSock`, no detail text in logs.
- New or changed logic is covered, including its **failure paths**: offline, timeouts, partial failure, double taps, retries, empty and huge inputs.
- A test would **fail without the change** - it proves the behaviour, not just that code runs.
- No coverage-percentage target: cover what matters, not framework internals or generated code.

## How to run

- Full suite: `python3 -m unittest discover -s tests`
- One file: `python3 -m unittest tests.test_<name>`
- Real check: run `agentmon` against the real `~/.claude` (read-only) and open the page; the lead does this and says what was and was not checked. Fixtures are built by `tests/fixtures/make_fixtures.py` (synthetic, deterministic, includes a 300-agent session and multi-MB journal lines).
