# AUD-NN - audit of PR #N ([title])

- **Date:** [YYYY-MM-DD]
- **Auditor:** [agent / model - a different agent from the author]
- **Head reviewed:** [sha]
- **Verdict:** APPROVE | REQUEST CHANGES
- **Security section applied:** [yes / no] (required for auth, permissions, storage, secrets, payments,
  personal data)

This file is the durable, in-repo copy of the audit. The merge **gate** is still the PR comment
`Audit - PR #N` with `Verdict:` and `Head: <sha>` on the exact head commit; this archive is for history,
grep and citing the `AUD-NN` id on the work-package overview row. Optional for small projects.

## Findings

Ranked, with `file:line` and the resolution.

### High (fix before merge)

- [file:line] [finding] -> [resolution]

### Medium (fix before merge)

- [file:line] [finding] -> [resolution]

### Low (may become board follow-ups)

- [file:line] [finding] -> [follow-up ref]

## Confirmation audit (after fixes)

- **Head:** [sha] &nbsp; **Verdict:** [APPROVE] &nbsp; (posted as `Confirmation audit - PR #N`)
