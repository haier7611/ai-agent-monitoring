#!/bin/bash
# Installs AI Agent Monitoring (menu bar app + monitor) on macOS 13 or later.
#
#   curl -fsSL https://github.com/haier7611/ai-agent-monitoring/releases/latest/download/install.sh | bash
#
# What it does: checks macOS and the Command Line Tools, downloads the pinned
# release zip and its SHA-256 file from GitHub, verifies the checksum, quits a
# running copy, puts the app in /Applications (or ~/Applications if that is not
# writable - never sudo) and opens it. No telemetry, no other downloads.
#
# The whole script is one function, called on the last line: a download cut
# short never runs a partial installer.
#
# Overrides:
#   AAM_VERSION=x.y.z      install another release instead of the pinned one
# Test-only (used by tests/test_install.py; not for normal installs):
#   AAM_TEST_BASE_URL      download from http://127.0.0.1:<port>/... or http://localhost:<port>/... only
#   AAM_TEST_APPS_DIR      install into this folder instead of /Applications
#   AAM_TEST_APP_NAME      bundle name to install and quit instead of "AI Agent Monitoring" (dummy apps)
#   AAM_TEST_NO_OPEN=1     do not open the app afterwards
#   AAM_TEST_NO_CLT=1      act as if the Command Line Tools were missing, without starting Apple's installer
set -euo pipefail

main() {
    PINNED_VERSION="0.1.0"
    REPO_URL="https://github.com/haier7611/ai-agent-monitoring"
    VERSION="${AAM_VERSION:-$PINNED_VERSION}"
    APP_NAME="${AAM_TEST_APP_NAME:-AI Agent Monitoring}"
    APPS_DIR="${AAM_TEST_APPS_DIR:-/Applications}"

    say() { printf '%s\n' "$*"; }
    fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

    case "$VERSION" in
        *[!0-9.]* | "" | .* | *. | *..*) fail "AAM_VERSION must look like 1.2.3 (got '$VERSION')." ;;
    esac
    case "$APP_NAME" in
        *[!A-Za-z0-9\ ._-]* | "" | .*) fail "AAM_TEST_APP_NAME may hold only letters, digits, spaces, '.', '_' and '-'." ;;
    esac

    if [ -n "${AAM_TEST_BASE_URL:-}" ]; then
        LOCAL_URL_RE='^http://(127\.0\.0\.1|localhost):[0-9]{1,5}/[A-Za-z0-9._/-]*$'
        if [[ "$AAM_TEST_BASE_URL" =~ $LOCAL_URL_RE ]]; then
            BASE_URL="${AAM_TEST_BASE_URL%/}"
        else
            fail "AAM_TEST_BASE_URL is for tests only and must start with http://127.0.0.1:<port>/ or http://localhost:<port>/."
        fi
        CURL_PROTO="=http"
    else
        BASE_URL="$REPO_URL/releases/download/v$VERSION"
        CURL_PROTO="=https"
    fi
    ZIP="AI-Agent-Monitoring-$VERSION.zip"

    # 1. macOS 13 or later. The app is universal (Apple silicon and Intel).
    [ "$(uname -s)" = "Darwin" ] || fail "AI Agent Monitoring runs on macOS only."
    MACOS="$(sw_vers -productVersion)"
    [ "${MACOS%%.*}" -ge 13 ] 2>/dev/null || fail "macOS 13 or later is needed (this Mac has $MACOS)."
    say "macOS $MACOS on $(uname -m) - installing AI Agent Monitoring $VERSION."

    # 2. Command Line Tools: the monitor runs on /usr/bin/python3, which is only a
    #    stub until the tools are installed. Check xcode-select first, so the stub
    #    is never run (it would open Apple's dialog by itself).
    clt_ok() {
        [ -z "${AAM_TEST_NO_CLT:-}" ] &&
            xcode-select -p >/dev/null 2>&1 &&
            /usr/bin/python3 -c 'import sys' >/dev/null 2>&1
    }
    if ! clt_ok; then
        say "The Command Line Tools are needed (they provide /usr/bin/python3, which runs the monitor)."
        if [ -n "${AAM_TEST_NO_CLT:-}" ]; then
            say "(test: would run xcode-select --install)"
        else
            xcode-select --install >/dev/null 2>&1 || true
        fi
        say "Apple's installer should now be open: click Install and wait for it to finish."
        fail "re-run this command when it finishes."
    fi

    # 3. Download and verify.
    TMP="$(mktemp -d "${TMPDIR:-/tmp}/aam-install.XXXXXX")"
    STAGE=""
    trap 'rm -rf "$TMP"; if [ -n "$STAGE" ]; then rm -rf "$STAGE"; fi' EXIT
    fetch() {
        curl --fail --silent --show-error --location --tlsv1.2 --proto "$CURL_PROTO" --proto-redir "$CURL_PROTO" \
            --max-time 300 --output "$TMP/$1" "$BASE_URL/$1" ||
            fail "could not download $BASE_URL/$1"
    }
    say "Downloading $ZIP ..."
    fetch "$ZIP"
    fetch "$ZIP.sha256"
    EXPECTED="$(awk 'NR == 1 { print $1 }' "$TMP/$ZIP.sha256")"
    case "$EXPECTED" in
        *[!0-9a-f]* | "") fail "the checksum file is not a SHA-256 checksum - nothing was installed." ;;
    esac
    [ "${#EXPECTED}" -eq 64 ] || fail "the checksum file is not a SHA-256 checksum - nothing was installed."
    if ! (cd "$TMP" && printf '%s  %s\n' "$EXPECTED" "$ZIP" | shasum -a 256 -c - >/dev/null 2>&1); then
        fail "checksum mismatch for $ZIP - the download is damaged or was changed. Nothing was installed."
    fi
    say "Checksum OK."

    mkdir "$TMP/x"
    ditto -x -k "$TMP/$ZIP" "$TMP/x"
    NEW_APP="$TMP/x/$APP_NAME.app"
    [ -d "$NEW_APP/Contents/MacOS" ] || fail "the download does not contain $APP_NAME.app - nothing was installed."

    # Where it goes. Stage the new copy next to it (same volume), so the swap
    # below is two renames.
    if [ ! -d "$APPS_DIR" ] || [ ! -w "$APPS_DIR" ]; then
        say "$APPS_DIR is not writable; using $HOME/Applications instead."
        if [ -d "$APPS_DIR/$APP_NAME.app" ]; then
            say "Note: the old copy in $APPS_DIR stays; delete it yourself to avoid two copies."
        fi
        APPS_DIR="$HOME/Applications"
        mkdir -p "$APPS_DIR"
    fi
    DEST="$APPS_DIR/$APP_NAME.app"
    STAGE="$APPS_DIR/.$APP_NAME.app.new-$$"
    OLD="$APPS_DIR/.$APP_NAME.app.old-$$"
    ditto "$NEW_APP" "$STAGE"

    # 4. Quit a running copy (any location), then replace the app.
    running_pid() {
        # awk reads all of ps's output (no early exit), so pipefail never sees a SIGPIPE.
        ps -axo pid=,comm= | awk -v want="/$APP_NAME.app/Contents/MacOS/" 'index($0, want) && !p { p = $1 } END { if (p) print p }'
    }
    PID="$(running_pid)"
    if [ -n "$PID" ]; then
        say "Quitting the running copy ..."
        osascript -e "tell application \"$APP_NAME\" to quit" >/dev/null 2>&1 || true
        for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
            kill -0 "$PID" 2>/dev/null || break
            sleep 0.5
        done
        if kill -0 "$PID" 2>/dev/null; then
            kill -TERM "$PID" 2>/dev/null || true   # the app stops its monitor on SIGTERM too
            sleep 3
        fi
        if kill -0 "$PID" 2>/dev/null; then
            fail "$APP_NAME is still running. Quit it from its menu, then re-run this command."
        fi
    fi

    # Swap: old copy aside, new copy in, old copy removed; put the old one back
    # if the new one cannot be moved in.
    if [ -e "$DEST" ]; then
        mv "$DEST" "$OLD" || fail "could not move the old $DEST aside - nothing was changed."
    fi
    if ! mv "$STAGE" "$DEST"; then
        if [ -e "$OLD" ]; then mv "$OLD" "$DEST" || true; fi
        fail "could not move the new app into $DEST - the old copy was put back."
    fi
    rm -rf "$OLD" || say "Note: could not remove the old copy at $OLD; delete it yourself."

    # 5. Open it. On first launch the app turns on Start at Login by itself.
    if [ -z "${AAM_TEST_NO_OPEN:-}" ]; then
        open "$DEST"
    fi

    # 6. Where it went and what next.
    say ""
    say "Installed: $DEST"
    say "Open the dashboard: click the AI Agent Monitoring icon in the menu bar, then Open Dashboard."
    say "It starts at login; turn that off in its menu (Start at Login)."
    say "Uninstall: curl -fsSL $REPO_URL/releases/latest/download/uninstall.sh | bash"
}

main "$@"
