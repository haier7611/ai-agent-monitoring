# WP-07 - Release and one-line install

**Status:** Building &nbsp;|&nbsp; **Depends on:** WP-08..12 &nbsp;|&nbsp; **ADR:** ADR-017 &nbsp;|&nbsp; **Audit:** -

## Goal
Anyone on a Mac can install with one command, and the repo is ready for a public v0.1.0 release that the owner publishes himself.

## Scope
- `install.sh` (repo root, short and readable, `set -euo pipefail`, POSIX-ish bash 3.2 as shipped by macOS):
  1. macOS 13+ check; arch detect (universal app, so informational).
  2. Command Line Tools check (`xcode-select -p` and a working `/usr/bin/python3 -c 'import sys'`); if missing, run `xcode-select --install`, explain, exit 1 with "re-run this command when it finishes".
  3. Download `AI-Agent-Monitoring-<version>.zip` and `.sha256` from the pinned GitHub Release (`https://github.com/haier7611/ai-agent-monitoring/releases/download/v<version>/...`; version pinned in the script, override with `AAM_VERSION`), verify SHA-256 with `shasum -a 256 -c`, abort on mismatch.
  4. Quit a running copy (`osascript -e 'quit app "AI Agent Monitoring"'`, then wait for the process to exit), replace `/Applications/AI Agent Monitoring.app` (fallback `~/Applications` if /Applications is not writable; never sudo), `ditto -x -k`.
  5. Open it (`open -a`); the app turns on Start at Login itself on first launch.
  6. Print where it went, how to open the dashboard (menu bar icon or `agentmon url` is not on PATH - say "click the menu bar icon"), and the uninstall one-liner.
  No telemetry, no other downloads, temp dir cleaned with a trap.
- `uninstall.sh`: quit the app, unregister the login item (the app's own Quit + delete is enough on macOS 13+; also `sfltool`-free), remove the app, ask before deleting `~/Library/Application Support/AI Agent Monitoring` (the access code) and the app's preferences plist; `--yes` to skip the question.
- `scripts/release.sh <version>`: run all test suites, build the universal release app (existing build script), zip it with `ditto -c -k --keepParent`, write the `.sha256`, put both in `dist/` (gitignored), print the exact `gh release create` command for the owner to run (never runs it). Bumps nothing automatically; checks `CHANGELOG.md` has a `## [<version>]` section and the version in pyproject/Info.plist matches, else fails.
- README (keep the WP-12 logo and Trademarks sections as they are): what it is (2 lines + one screenshot placeholder `[SCREENSHOT]`), one-line install and uninstall, requirements (macOS 13+, Command Line Tools), what it reads and what it never does (local only, read-only, no network, presentation mode), measured RAM table (monitor and menu app, from this WP's measurements, Activity Monitor "Memory" and RSS), developer mode (`python3 -m ai_agent_monitoring`, port 7312), build from source, licence (MIT) + trademarks link.
- `.github/workflows/ci.yml`: on push/PR, macOS runner, Python unit tests (system python3 and 3.12 via setup-python), `node --test`, Swift tests + release build via `scripts/build_menubar.sh`; no secrets, no deploy, pinned action versions (full commit SHAs).
- Measurements for the README and the budget decision: idle/after-use monitor RSS and a 60-min soak of the release menu app (RSS + phys_footprint every minute, scratch HOME, mock or real service on a test port) - report whether it grows.
- CHANGELOG `## [0.1.0] - unreleased` section listing WP-01..12; version 0.1.0 in pyproject and Info.plist.

## Out
Homebrew tap, Apple signing/notarisation (ADR-017 later step), making the repo public, creating the GitHub Release (owner does these).

## Acceptance criteria
- [x] `bash install.sh` against a local file server serving a test release (env override for the base URL in a test-only variable) installs into a scratch Applications folder, verifies the checksum, and refuses a tampered zip; `shellcheck`-clean if shellcheck exists, else `bash -n`. - tests/test_install.py (14 installer/uninstaller cases on a dummy app, local `http.server` on a free 127.0.0.1 port, scratch HOME and Applications); by hand: the real release build (bundle renamed so the quit step can never match the owner's running copy) installed into a scratch folder, signature still valid, no quarantine flag, a one-byte-changed zip refused; quit step tested on a running dummy AppleScript applet (quit by Apple Event, then replaced). shellcheck is not installed: `bash -n` only.
- [x] `uninstall.sh` removes what install added (scratch folders) and asks before deleting the access code. - tests: "n" and no answer keep it, "y" and `--yes` delete it, `~/Applications` copy removed.
- [x] `scripts/release.sh 0.1.0` produces `dist/*.zip` + `.sha256` and the printed `gh` command; fails on a version mismatch. - full run green (Python 343 on 3.9 and 3.14, node 88, Swift 154, universal build), zip 315 KB; `9.9.9` fails before any test runs (tested).
- [x] README complete per scope; CI workflow valid YAML with pinned actions. - YAML parsed with Ruby's YAML; checkout v7.0.1, setup-python v7.1.0, setup-node v7.1.0 by commit SHA. Not run on GitHub (no push).
- [x] 60-min soak result reported (growth or not), README RAM table filled with measured figures. - No growth: footprint 16 MB at 20 s, 15 MB from minute 1 to 60; RSS 46 MB -> 21-30 MB (fell); service child 11.9-13.6 MB, CPU 0.0. Build used: release flags (`-Osize`, dead-strip, stripped) plus `-D DEBUG` (arm64), because a true release build is fixed to port 7311, where the owner's app runs; the debug hooks gave a test port, scratch token, fixtures and the fake login item. Menu opened once at start.

AUD-07 fixes: both scripts are wrapped in `main` and called on the last line (every truncated prefix is tested piped into bash, as is the full piped run); the app swap stages the new copy and uses two renames, putting the old copy back on failure; tests for the HTTPS-only curl flags and the quit path (dummy process, osascript stub); `release.sh` fails on a dirty tree unless `--allow-dirty` and checks the signature and zip contents; `measure.sh` and `service_poll_rss.py` report only (ADR-018); README memory table shows "Memory" first, says the figures are measured, not guaranteed, and explains the checksum's trust limit. dist/ is from before these fixes: re-run `scripts/release.sh 0.1.0` after committing.
