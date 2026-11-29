#!/bin/bash
# SubagentStop: warn (never block) if monitor or menu bar processes are still running.
left=$(pgrep -fl 'ai_agent_monitoring|AI Agent Monitoring' 2>/dev/null | grep -v pgrep | wc -l | tr -d ' ')
if [ "${left:-0}" -gt 0 ]; then
  printf '{"systemMessage":"%s monitor/menu-bar process(es) still running after a subagent finished - check none are leftovers (pgrep -fl ai_agent_monitoring)."}\n' "$left"
fi
exit 0
