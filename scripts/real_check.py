#!/usr/bin/env python3
"""Counts-only check of the monitor against the REAL ~/.claude (read-only).

The one allowed way for an agent to look at real data (see .claude/hooks).
It prints numbers and fixed enum values only - never names, paths, cwd,
prompts, results or messages - and exits 1 if a spec invariant fails.

Usage: /usr/bin/python3 scripts/real_check.py [--max-sessions N]
"""
import argparse
import collections
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from ai_agent_monitoring import sessions as sessions_mod  # noqa: E402
from ai_agent_monitoring.graph import SessionGraph  # noqa: E402

STATUSES = {"working", "quiet", "waiting", "done", "failed", "abandoned", "idle"}
KINDS = {"main", "direct", "workflow", "nested"}
FAMILIES = {"opus", "sonnet", "haiku", "fable", "other", "unknown"}
SESSION_STATES = {"working", "idle", "ended"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-sessions", type=int, default=6,
                    help="graphs to build: all live sessions plus the largest ended ones, up to N (default 6)")
    args = ap.parse_args()

    claude_dir = os.path.expanduser("~/.claude")
    now = time.time()
    failures = []

    result = sessions_mod.scan(claude_dir, now=now)
    ss = result.sessions
    states = collections.Counter(s.state for s in ss)
    print("sessions: %d  states: %s  ps_ok: %s" % (len(ss), dict(states), result.ps_ok))
    bad_states = set(states) - SESSION_STATES
    if bad_states:
        failures.append("unknown session state(s): %d kind(s)" % len(bad_states))

    # Titles (WP-11): counts only, never the text
    served = sessions_mod.api_payload(result)["sessions"]
    titled = sum(1 for x in served if x.get("title") and x["title"] != x.get("project"))
    too_long = sum(1 for x in served if len(x.get("title") or "") > sessions_mod.TITLE_MAX)
    control = sum(1 for x in served if any(sessions_mod._drop_char(ord(ch)) for ch in (x.get("title") or "")))
    missing = sum(1 for x in served if not isinstance(x.get("title"), str))
    # a "derived" session-file name is a placeholder "<folder>-<hex>"; it must never be served
    placeholder = 0
    for sess, x in zip(ss, served):
        base = os.path.basename((sess.cwd or "").rstrip("/")).lower()
        if base and re.fullmatch(re.escape(base) + r"-[0-9a-f]{2,8}", (x.get("title") or "").lower()):
            placeholder += 1
    print("titles: %d/%d not the project name (%.0f%%)  over %d chars: %d  with control chars: %d  missing: %d  placeholder: %d"
          % (titled, len(served), 100.0 * titled / max(1, len(served)), sessions_mod.TITLE_MAX,
             too_long, control, missing, placeholder))
    if placeholder:
        failures.append("%d title(s) look like a derived placeholder <folder>-<hex>" % placeholder)
    if too_long:
        failures.append("%d title(s) over %d characters" % (too_long, sessions_mod.TITLE_MAX))
    if control:
        failures.append("%d title(s) with control characters" % control)
    if missing:
        failures.append("%d session(s) without a title field" % missing)
    if served and not titled:
        failures.append("no session has a title other than its project name")

    live = [s for s in ss if s.live]
    ended = sorted((s for s in ss if not s.live), key=lambda s: -(s.agent_count or 0))
    pick = (live + ended)[: max(args.max_sessions, len(live))]

    totals = collections.Counter()
    for i, s in enumerate(pick, 1):
        g = SessionGraph(claude_dir, s.id)
        g.refresh()
        busy = result.statuses.get(s.id) == "busy" if s.live else None
        d = g.to_dict(now=now, live=s.live, busy=busy)
        agents = d.get("agents", [])
        status = collections.Counter(a.get("status") for a in agents)
        kind = collections.Counter(a.get("kind") for a in agents)
        fam = collections.Counter(a.get("family") for a in agents)
        edges = collections.Counter(e.get("kind") for e in d.get("edges", []))
        mains = [a for a in agents if a.get("kind") == "main"]
        if mains and mains[0].get("name") != result.titles.get(s.id):
            failures.append("graph %d: main agent name is not the session title" % i)
        print("graph %d: live=%s agents=%d workflows=%d kinds=%s status=%s family=%s edges=%s"
              % (i, s.live, len(agents), len(d.get("workflows", [])), dict(kind),
                 dict(status), dict(fam), dict(edges)))
        totals.update(fam)

        # Spec invariants (5.2, 5.3)
        if len(mains) != 1:
            failures.append("graph %d: %d main agents (expected 1)" % (i, len(mains)))
        for m in mains:
            if m.get("status") == "waiting":
                failures.append("graph %d: main session is 'waiting'" % i)
            if not s.live and m.get("status") not in ("done", "abandoned"):
                failures.append("graph %d: ended session's main is not done/abandoned" % i)
        if set(status) - STATUSES:
            failures.append("graph %d: unknown agent status value(s)" % i)
        if set(kind) - KINDS:
            failures.append("graph %d: unknown agent kind value(s)" % i)
        if set(fam) - FAMILIES:
            failures.append("graph %d: unknown family value(s)" % i)
        ids = {a.get("id") for a in agents}
        orphans = sum(1 for a in agents if a.get("kind") != "main" and a.get("parentId") not in ids)
        if orphans:
            failures.append("graph %d: %d agent(s) whose parent is not in the graph" % (i, orphans))

    unknown_share = (totals["unknown"] + totals["other"]) / max(1, sum(totals.values()))
    print("families overall: %s  unknown+other share: %.1f%%" % (dict(totals), unknown_share * 100))
    if unknown_share > 0.05:
        failures.append("more than 5%% of agents have family unknown/other")

    if failures:
        print("FAIL (%d):" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("OK - all invariants hold")
    return 0


if __name__ == "__main__":
    sys.exit(main())
