# Reliability

> **Fill this in when the app is live.** Before go-live it stays a stub. Tier-2.

How we know the running system is healthy, what we promise, and what to do when it breaks.

## SLOs and error budget

- **SLI** (what we measure): [e.g. successful HTTP responses / total requests].
- **SLO** (the target): [e.g. 99.9% over a rolling 30 days].
- **Error budget**: 100% - SLO ([e.g. 0.1% ~= 43 min/month]).
- **Policy when the budget is spent**: stop new features, fix reliability first, until the service is back inside the SLO.

## Observability (three pillars)

- **Logs** - structured, with a request id; no secrets, no unnecessary personal data. Where: [store]. Retention: [n days].
- **Metrics** - the few that matter (request rate, error rate, latency; or saturation for a resource). Dashboard: [link].
- **Traces** - enabled on [the slow / cross-service paths] so a bad request can be followed end to end.

## Runbook template - one per alert

Copy into `docs/ops/runbooks/RB-NN-<alert>.md`. Rule: every alert has a runbook or it is not a real alert.

```
# Runbook: <alert name>
- Symptom / what fired:
- Impact (who / what is broken):
- First checks (commands, dashboards):
- Fix steps (ordered, safe to paste):
- If that fails / escalate to:
- Related: SLO, dashboard, past postmortems.
```

## Postmortem template - blameless

Copy into `docs/ops/postmortems/PM-YYYY-MM-DD-<slug>.md` after any incident. Blame the system and the process, never the person.

```
# Postmortem: <incident>  (blameless)
- Summary and user impact:
- Duration (UTC start - end):
- Timeline (UTC):
- Root cause (systems + process, not people):
- What went well / what was hard:
- Action items (owner, due) - tracked on the board as follow-ups.
```
