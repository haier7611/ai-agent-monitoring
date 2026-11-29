#!/bin/bash
# Removes AI Agent Monitoring from this Mac.
#
#   curl -fsSL https://github.com/haier7611/ai-agent-monitoring/releases/latest/download/uninstall.sh | bash
#   bash uninstall.sh --yes      also delete the access code and preferences without asking
#
# Quits the app (it stops its monitor), removes the app from /Applications and
# ~/Applications (deleting the app also removes its Start at Login entry on
# macOS 13+), then asks before deleting the access code folder and the app's
# preferences.
#
# The whole script is one function, called on the last line: a download cut
# short never runs a partial uninstaller.
#
# Test-only (used by tests/test_install.py; not for normal use):
#   AAM_TEST_APPS_DIR      look in this folder instead of /Applications
#   AAM_TEST_APP_NAME      bundle name to quit and remove instead of "AI Agent Monitoring" (dummy apps)
#   AAM_TEST_BUNDLE_ID     preferences domain instead of local.ai-agent-monitoring.menubar
set -euo pipefail

main() {
    APP_NAME="${AAM_TEST_APP_NAME:-AI Agent Monitoring}"
    APPS_DIR="${AAM_TEST_APPS_DIR:-/Applications}"
    BUNDLE_ID="${AAM_TEST_BUNDLE_ID:-local.ai-agent-monitoring.menubar}"
    DATA_DIR="$HOME/Library/Application Support/AI Agent Monitoring"
    PREFS="$HOME/Library/Preferences/$BUNDLE_ID.plist"

    say() { printf '%s\n' "$*"; }
    fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

    YES=""
    for arg in "$@"; do
        case "$arg" in
            --yes | -y) YES=1 ;;
            *) fail "unknown option '$arg' (only --yes)" ;;
        esac
    done
    case "$APP_NAME" in
        *[!A-Za-z0-9\ ._-]* | "" | .*) fail "AAM_TEST_APP_NAME may hold only letters, digits, spaces, '.', '_' and '-'." ;;
    esac
    case "$BUNDLE_ID" in
        *[!A-Za-z0-9.-]* | "" | .*) fail "AAM_TEST_BUNDLE_ID may hold only letters, digits, '.' and '-'." ;;
    esac

    # 1. Quit a running copy (any location).
    running_pid() {
        # awk reads all of ps's output (no early exit), so pipefail never sees a SIGPIPE.
        ps -axo pid=,comm= | awk -v want="/$APP_NAME.app/Contents/MacOS/" 'index($0, want) && !p { p = $1 } END { if (p) print p }'
    }
    PID="$(running_pid)"
    if [ -n "$PID" ]; then
        say "Quitting $APP_NAME ..."
        osascript -e "tell application \"$APP_NAME\" to quit" >/dev/null 2>&1 || true
        for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
            kill -0 "$PID" 2>/dev/null || break
            sleep 0.5
        done
        if kill -0 "$PID" 2>/dev/null; then
            kill -TERM "$PID" 2>/dev/null || true
            sleep 3
        fi
        if kill -0 "$PID" 2>/dev/null; then
            fail "$APP_NAME is still running. Quit it from its menu, then re-run this command."
        fi
    fi

    # 2. Remove the app.
    REMOVED=""
    for dir in "$APPS_DIR" "$HOME/Applications"; do
        if [ -d "$dir/$APP_NAME.app" ]; then
            rm -rf "$dir/$APP_NAME.app"
            say "Removed $dir/$APP_NAME.app"
            REMOVED=1
        fi
    done
    [ -n "$REMOVED" ] || say "$APP_NAME.app was not found in $APPS_DIR or $HOME/Applications."

    # 3. Access code and preferences: ask first (default: keep).
    if [ ! -e "$DATA_DIR" ] && [ ! -e "$PREFS" ]; then
        say "Done."
        return 0
    fi
    if [ -z "$YES" ]; then
        say "Also delete the access code ($DATA_DIR) and preferences ($PREFS)? [y/N]"
        ANSWER=""
        if [ -f "${BASH_SOURCE[0]:-}" ]; then
            read -r ANSWER || true              # run as a file: stdin is free
        elif [ -r /dev/tty ]; then
            read -r ANSWER 2>/dev/null </dev/tty || true    # piped into bash: stdin is this script
        fi
        case "$ANSWER" in
            y | Y | yes | YES | Yes) YES=1 ;;
        esac
    fi
    if [ -n "$YES" ]; then
        rm -rf "$DATA_DIR"
        defaults delete "$BUNDLE_ID" >/dev/null 2>&1 || true
        rm -f "$PREFS"
        say "Deleted the access code and preferences."
    else
        say "Kept the access code and preferences."
    fi
    say "Done."
}

main "$@"
