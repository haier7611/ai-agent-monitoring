#!/bin/bash
# Prepares a release in dist/ (ADR-017). It never publishes anything: it prints
# the `gh release create` command for the owner to run.
#
#   scripts/release.sh 0.1.0
#   scripts/release.sh 0.1.0 --allow-dirty   (testing only: build from uncommitted changes)
#
# Checks that the version matches everywhere (pyproject.toml, the package,
# menubar/Info.plist, install.sh's pinned version) and that CHANGELOG.md has a
# "## [<version>]" section; bumps nothing. Then runs every test suite, builds
# the universal release app with scripts/build_menubar.sh, zips it with ditto
# and writes dist/:
#   AI-Agent-Monitoring-<version>.zip, .zip.sha256, install.sh, uninstall.sh,
#   RELEASE-NOTES-<version>.md (the CHANGELOG section)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

fail() { printf 'release: %s\n' "$*" >&2; exit 1; }

USAGE="usage: scripts/release.sh <version> [--allow-dirty]   (e.g. 0.1.0)"
VERSION=""
ALLOW_DIRTY=""
for arg in "$@"; do
    case "$arg" in
        --allow-dirty) ALLOW_DIRTY=1 ;;
        -*) fail "$USAGE" ;;
        *) [ -z "$VERSION" ] || fail "$USAGE"; VERSION="$arg" ;;
    esac
done
[ -n "$VERSION" ] || fail "$USAGE"
case "$VERSION" in
    *[!0-9.]* | "" | .* | *. | *..*) fail "version must look like 1.2.3 (got '$VERSION')" ;;
esac

# 1. Version checks (fail before any slow step).
check() {   # check <file> <found>
    [ "$2" = "$VERSION" ] || fail "$1 says '${2:-nothing}', expected $VERSION"
}
check pyproject.toml "$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)"
check ai_agent_monitoring/__init__.py "$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ai_agent_monitoring/__init__.py)"
check menubar/Info.plist "$(plutil -extract CFBundleShortVersionString raw -o - menubar/Info.plist)"
check install.sh "$(sed -n 's/^ *PINNED_VERSION="\(.*\)"/\1/p' install.sh)"
VERSION_RE="$(printf '%s' "$VERSION" | sed 's/\./\\./g')"
CHANGES="$(grep -n "^## \[$VERSION_RE\]" CHANGELOG.md || true)"
[ -n "$CHANGES" ] || fail "CHANGELOG.md has no '## [$VERSION]' section"
case "$CHANGES" in
    *unreleased*) echo "release: warning - CHANGELOG still says '## [$VERSION] - unreleased'; put the release date there before tagging." >&2 ;;
esac

# A release is built from committed code only.
DIRTY="$(git status --porcelain 2>/dev/null)" || fail "not a git checkout (git status failed)"
if [ -n "$DIRTY" ]; then
    if [ -n "$ALLOW_DIRTY" ]; then
        echo "release: warning - building from uncommitted changes (--allow-dirty); do not publish this zip." >&2
    else
        fail "the working tree has uncommitted changes; commit them first (or --allow-dirty for a test build)"
    fi
fi

# 2. Every test suite.
echo "== Python tests (/usr/bin/python3)"
/usr/bin/python3 -m unittest discover -s tests
if command -v python3 >/dev/null 2>&1 && [ "$(command -v python3)" != /usr/bin/python3 ]; then
    echo "== Python tests ($(command -v python3))"
    python3 -m unittest discover -s tests
fi
if command -v node >/dev/null 2>&1; then
    echo "== JS tests"
    node --test 'tests/js/*.test.mjs'
else
    fail "node is needed for the front-end tests (dev only)"
fi
echo "== Swift tests"
scripts/build_menubar.sh --test

# 3. Release build, zip, checksum.
echo "== Release build"
scripts/build_menubar.sh
APP="build/AI Agent Monitoring.app"
BUILT="$(plutil -extract CFBundleShortVersionString raw -o - "$APP/Contents/Info.plist")"
[ "$BUILT" = "$VERSION" ] || fail "built app says $BUILT, expected $VERSION"

ZIP="AI-Agent-Monitoring-$VERSION.zip"
mkdir -p dist
rm -f "dist/$ZIP" "dist/$ZIP.sha256"
codesign --verify --deep --strict "$APP" || fail "the built app's signature does not verify"
ditto -c -k --keepParent "$APP" "dist/$ZIP"
TOP="$(zipinfo -1 "dist/$ZIP" | awk -F/ '{ print $1 }' | sort -u)"
[ "$TOP" = "AI Agent Monitoring.app" ] || fail "the zip should hold only 'AI Agent Monitoring.app' at its top level"
(cd dist && shasum -a 256 "$ZIP" > "$ZIP.sha256" && shasum -a 256 -c "$ZIP.sha256" >/dev/null)
cp install.sh uninstall.sh dist/
awk -v head="## [$VERSION]" '
    index($0, head) == 1 { on = 1; next }
    on && /^## \[/ { exit }
    on { print }
' CHANGELOG.md > "dist/RELEASE-NOTES-$VERSION.md"

echo
echo "Ready in dist/:"
ls -l "dist/$ZIP" "dist/$ZIP.sha256" dist/install.sh dist/uninstall.sh "dist/RELEASE-NOTES-$VERSION.md"
echo
echo "To publish (owner only - this script never runs it):"
echo
echo "  gh release create v$VERSION \\"
echo "    \"dist/$ZIP\" \"dist/$ZIP.sha256\" dist/install.sh dist/uninstall.sh \\"
echo "    --repo haier7611/ai-agent-monitoring --title \"v$VERSION\" --notes-file \"dist/RELEASE-NOTES-$VERSION.md\""
