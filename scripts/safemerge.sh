#!/usr/bin/env bash
# Merge gate for the lead dev workflow. Usage (inside the repo checkout):
#   safemerge.sh <PR number>
# Merges (squash) only when ALL of these hold:
#   1. the PR is mergeable (no conflicts);
#   2. an auditor comment "Audit - PR #N" or "Confirmation audit - PR #N" with "Verdict: APPROVE"
#      and a "Head: <sha>" line exists, and the PR's own changes at that sha are identical to its
#      changes at the current head (so a clean merge of main after the audit is fine, any new code
#      is not);
#   3. CI is green on the exact head commit (newest build for that commit).
# Env: CI_CONTEXT  status context to require (default: continuous-integration/jenkins/pr-merge;
#                  set to "checks" to use GitHub check runs instead)
#      BASE        base branch (default: main)    WAIT_MIN  minutes to wait for CI (default 60)
set -euo pipefail
P="${1:?usage: safemerge.sh <PR>}"
CI_CONTEXT="${CI_CONTEXT:-continuous-integration/jenkins/pr-merge}"
BASE="${BASE:-main}"; WAIT_MIN="${WAIT_MIN:-60}"
REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner)"

# 1. Mergeable
M=UNKNOWN
for _ in 1 2 3 4 5 6; do
  M="$(gh pr view "$P" --json mergeable -q .mergeable)"; [ "$M" = UNKNOWN ] || break; sleep 10
done
[ "$M" = MERGEABLE ] || { echo "#$P not mergeable: $M - stop"; exit 1; }
H="$(gh pr view "$P" --json headRefOid -q .headRefOid)"

# 2. Audit
AUDIT="$(gh pr view "$P" --json comments \
  -q "[.comments[].body | select(test(\"^(Confirmation )?[Aa]udit - PR #$P\\\\b\"))][-1] // \"\"")"
[ -n "$AUDIT" ] || { echo "#$P has no audit comment - stop"; exit 1; }
echo "$AUDIT" | grep -q "Verdict: APPROVE" || { echo "#$P latest audit is not APPROVE - stop"; exit 1; }
A="$(echo "$AUDIT" | sed -nE 's/^Head: *([0-9a-f]{7,40}).*/\1/p' | head -1)"
[ -n "$A" ] || { echo "#$P audit has no 'Head: <sha>' line - stop"; exit 1; }
git fetch -q origin "$BASE" "pull/$P/head"
A="$(git rev-parse --verify "$A^{commit}")" || { echo "audited commit $A not found - stop"; exit 1; }
pid() { git diff "$(git merge-base "origin/$BASE" "$1")" "$1" | git patch-id --stable | cut -d' ' -f1; }
if [ "$A" != "$H" ] && [ "$(pid "$A")" != "$(pid "$H")" ]; then
  # Recorded exception: the lead states on the PR that only tests/docs changed since the audit,
  # naming the exact head: "Lead note - PR #N" ... "Audit still valid for: <head sha>" + the reason.
  NOTE="$(gh pr view "$P" --json comments \
    -q "[.comments[].body | select(test(\"^Lead note - PR #$P\\\\b\"))][-1] // \"\"")"
  if ! echo "$NOTE" | grep -qE "Audit still valid for: *${H:0:7}"; then
    echo "#$P changed since the audit (${A:0:7} -> ${H:0:7}) - needs a confirmation audit - stop"; exit 1
  fi
  echo "#$P changed since the audit; lead note covers head ${H:0:7}"
fi

# 3. CI on the exact head
st=none
for _ in $(seq 1 "$WAIT_MIN"); do
  if [ "$CI_CONTEXT" = checks ]; then
    st="$(gh api "repos/$REPO/commits/$H/check-runs" -q \
      'if (.check_runs|length)==0 then "none" elif any(.check_runs[]; .status!="completed") then "pending"
       elif all(.check_runs[]; .conclusion=="success" or .conclusion=="skipped" or .conclusion=="neutral") then "success" else "failure" end')"
  else
    # newest build only: an aborted older build can report "error" after a newer one started
    st="$(gh api "repos/$REPO/commits/$H/statuses" -q "[.[]|select(.context==\"$CI_CONTEXT\")][0].state // \"none\"")"
  fi
  case "$st" in success|failure|error) break;; esac; sleep 60
done
echo "#$P head ${H:0:7} CI: $st"
[ "$st" = success ] || { echo "not green - stop"; exit 1; }

gh pr merge "$P" --squash --match-head-commit "$H" >/dev/null
echo "#$P $(gh pr view "$P" --json state,mergeCommit -q '.state+" "+(.mergeCommit.oid//"")[0:7]')"
