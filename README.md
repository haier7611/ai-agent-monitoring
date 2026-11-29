<p align="center">
  <img src="ai_agent_monitoring/static/favicon.svg" width="96" height="96" alt="AI Agent Monitoring logo">
</p>

# AI Agent Monitoring

A tiny, local, read-only monitor for Claude Code sessions on one Mac: your sessions with their RAM, idle time and background tasks, and a live map of every agent in the session you pick, including workflow agents.
A small native menu bar app shows how many sessions are working; the monitor runs on the system Python, standard library only, and is built to use as little memory and CPU as possible.

[SCREENSHOT]

## Install

```
curl -fsSL https://github.com/haier7611/ai-agent-monitoring/releases/latest/download/install.sh | bash
```

The script checks your Mac, downloads the release zip from GitHub, verifies its SHA-256 checksum (it stops if it does not match), quits a running copy, puts `AI Agent Monitoring.app` in `/Applications` (or `~/Applications` if `/Applications` is not writable - it never uses sudo) and opens it. The app turns on Start at Login the first time it runs; macOS shows a "Login Item Added" notice. Then click the menu bar icon and choose **Open Dashboard**.

To read the script first: download [install.sh](https://github.com/haier7611/ai-agent-monitoring/releases/latest/download/install.sh), read it, then run `bash install.sh`.

## Uninstall

```
curl -fsSL https://github.com/haier7611/ai-agent-monitoring/releases/latest/download/uninstall.sh | bash
```

It quits the app, deletes it (which also removes its Start at Login entry), then asks before deleting the access code (`~/Library/Application Support/AI Agent Monitoring`) and the app's preferences. Add `--yes` (`bash uninstall.sh --yes`) to delete them without asking.

## Requirements

- macOS 13 (Ventura) or later, Apple silicon or Intel.
- The Command Line Tools, for `/usr/bin/python3`, which runs the monitor. If they are missing, the installer starts Apple's installer for you; re-run the install command when it finishes. (`xcode-select --install` does the same.)

## What it reads, and what it never does

- **Local only.** The monitor listens on 127.0.0.1 only (port 7311 for the menu bar app's monitor), checks the `Host` header and needs an access code on every API request. It makes no network calls; the page loads nothing from the internet (no CDN, no fonts, no analytics).
- **Read-only.** It reads Claude Code's own files under `~/.claude` (session files, transcripts, agent and workflow logs) and one `ps` snapshot for RAM. It never writes to them, never stops or messages a session, and never opens `~/.claude/sessions/*.key` or `messagingSock`.
- **Nothing kept.** Prompt, result and message text is read on demand for the agent you click, shown, and dropped. It is never stored, cached on disk or logged.
- **Presentation mode** hides task, result and message text and session titles (which can name clients), for sharing your screen.
- **Idle when unwatched.** With no dashboard open, the monitor only answers the menu bar app's poll every 15 s.
- **Download check.** The installer verifies the zip against a SHA-256 checksum published in the same GitHub Release. That catches a damaged or altered download, but not a release replaced by someone who controls the repository, because the checksum comes from the same place. Apple signing and notarisation (ADR-017, a later step) will close that gap; until then you can build from source.

## Memory use

Measured on macOS 26.6, Apple silicon, synthetic fixtures (3 sessions plus 30 extra, one session with 300 agents). RSS counts shared system pages; Activity Monitor's "Memory" column shows phys_footprint, which is lower.

These figures are measured, not guaranteed: they depend on the Mac, the macOS version and how many sessions you run (ADR-018).

| What | Activity Monitor "Memory" | RSS |
|---|---|---|
| Monitor, idle, no client yet (`/usr/bin/python3`) | 8.6-8.8 MB | 12.8 MB |
| Monitor, idle again after a dashboard was open and closed | - | 6.4-17.2 MB |
| Monitor, dashboard open on a 300-agent session (steady, 60 s) | - | 13.7-17.7 MB average |
| Monitor, first open of a 300-agent session (peak) | - | 16.0-17.8 MB |
| Monitor in service mode, menu bar app polling every 15 s (60 min) | - | 11.9-13.6 MB |
| Menu bar app, 20 s after launch (menu opened once) * | 16 MB | 46 MB |
| Menu bar app, after 60 min (no growth; RSS fell as macOS reclaimed shared pages) * | 15 MB | 27 MB |

Monitor ranges are two runs of `scripts/measure.sh`; RSS after use depends on how quickly macOS takes back freed pages. The browser tab is not counted (a tab alone is 50-90 MB).

\* Measured on a build with the release compiler settings plus the debug test hooks (a test port and a scratch home folder, so the soak could run next to an installed copy); earlier checks of the true release build gave the same range (11-16 MB "Memory", RSS 44-59 MB).

## Developer mode

Run the monitor straight from a checkout, without the menu bar app:

```
python3 -m ai_agent_monitoring          # or: agentmon, after pip install .
```

It starts on port 7312 (the next free port if that is taken), and prints a link with a new access code for each run; open it in your browser. `--claude-dir DIR` points it at another folder (for example the synthetic fixtures from `tests/fixtures/make_fixtures.py`). The menu bar app's monitor uses 7311, so both can run at once.

Tests:

```
python3 -m unittest discover -s tests
node --test 'tests/js/*.test.mjs'      # dev only; Node is never needed to run it
scripts/build_menubar.sh --test        # Swift unit tests
scripts/measure.sh                     # memory figures (reported, ADR-018)
```

`tests/test_install.py` runs `install.sh` and `uninstall.sh` against scratch folders and a local test server through the scripts' test-only `AAM_TEST_*` variables (listed at the top of each script). They are not for normal installs.

## Build from source

Needs the Command Line Tools (or Xcode) for `swiftc`.

```
git clone https://github.com/haier7611/ai-agent-monitoring.git
cd ai-agent-monitoring
scripts/build_menubar.sh               # build/AI Agent Monitoring.app (universal, ad-hoc signed)
ditto "build/AI Agent Monitoring.app" "/Applications/AI Agent Monitoring.app"
open "/Applications/AI Agent Monitoring.app"
```

See [menubar/README.md](menubar/README.md) for the menu bar app's details. Maintainers make a release with `scripts/release.sh <version>`, which checks versions, runs every test suite, builds the zip and checksum in `dist/` and prints the `gh release create` command to run by hand.

The app is signed ad hoc, not notarised. A copy installed with the command above or built yourself has no quarantine flag, so it opens normally.

## Licence

MIT - see [LICENSE](LICENSE). The name and logo are not covered; see Trademarks below.

## Trademarks

The MIT licence covers the source code. The name "AI Agent Monitoring" and the logo files listed in [assets/LICENSE-LOGO.md](assets/LICENSE-LOGO.md) are not covered by it.
