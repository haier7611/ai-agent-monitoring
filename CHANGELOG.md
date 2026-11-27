# Changelog

All notable changes to this project. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org) - MAJOR breaking, MINOR features, PATCH fixes; tag every production deploy.

## [Unreleased]

### Added
- `agentmon` / `python3 -m ai_agent_monitoring`: local server bound to 127.0.0.1, per-run token (`?t=` or `X-Token`), Host check, security headers, 403/405/404 JSON errors, next free port when 7311 is taken (WP-01).
- `fsguard`: the single gate for opening files under `--claude-dir`; refuses `sessions/*.key`, `messagingSock`, `../` escapes and symlinks pointing outside (WP-01).
- `model.py` dataclasses for sessions, agents, workflows and edges (spec 5.2) (WP-01).
- Server limits (AUD-01, ADR-011): absolute 10 s deadline for the request line and headers, at most 32 concurrent connections (over the cap closed at once, no thread); `hmac.compare_digest` fallback if `_operator._compare_digest` is missing (WP-01).
- `scripts/flood_rss.py`; `scripts/measure.sh` also measures RSS under a 2000-connection flood and enforces limits only on /usr/bin/python3 (ADR-010) (WP-01).
- Synthetic, deterministic fixture generator `tests/fixtures/make_fixtures.py` with `FORMATS.md`, unittest suite, and `scripts/measure.sh` for idle RSS (WP-01).
### Changed
### Deprecated
### Removed
### Fixed
### Security

## [0.1.0] - unreleased

- First version.
