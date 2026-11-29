#!/bin/bash
# PreToolUse (Bash): block shell commands that touch Claude Code's private data
# or the service access code. The one allowed reader is scripts/real_check.py,
# which prints counts only. Exit 2 = block, message on stderr goes to the agent.
cmd=$(jq -r '.tool_input.command // empty')
[ -z "$cmd" ] && exit 0
case "$cmd" in
  *scripts/real_check.py*) exit 0 ;;
esac
if printf '%s' "$cmd" | grep -Eq '\.claude/(projects|sessions)|Application Support/AI Agent Monitoring'; then
  echo "Blocked by project hook: this command touches private Claude Code data or the service access code. Use fixtures (tests/fixtures/make_fixtures.py), or run scripts/real_check.py for a counts-only check on real data." >&2
  exit 2
fi
exit 0
