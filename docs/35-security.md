# Security and privacy

> **Fill this in before go-live, or as soon as the app handles real user data.** Tier-2.

The threat model, what third-party code we ship, and what personal data we hold. The audit checklist's security section is the per-PR counterpart to this document.

## Threat model (STRIDE, per element)

Draw the data-flow diagram first (link it from `docs/diagrams/`), mark the trust boundaries, then walk each element (process / data store / data flow / external entity) through STRIDE.

| Element | Threat (STRIDE) | Mitigation | Status |
|---|---|---|---|
| [e.g. staff app -> API] | Spoofing (who is calling) | [auth token, server-side role check] | [done / open] |
| [e.g. database] | Tampering / Information disclosure | [rules layer, least privilege] | |

STRIDE = Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege. Re-run this pass whenever the data-flow diagram changes.

## Dependencies, licences and SBOM

- **SBOM**: generated in CI (CycloneDX) and committed per release as `sbom.json` - see `docs/ci-and-deploy` for the step.
- **Vuln scan**: CI runs a dependency scan; High / Critical blocks merge.
- **Licence policy**: allow MIT / Apache-2.0 / BSD; anything GPL / AGPL / unknown needs an ADR before it ships.

| Direct dependency | Version | Licence | Why we need it |
|---|---|---|---|
| [name] | | | |

## Privacy / data-processing record (GDPR Art. 30 style)

One row per category of personal data held.

| Data category | Purpose | Who can read it | Where stored (region) | Retention | Erasure route |
|---|---|---|---|---|---|
| [e.g. staff name + phone] | [rota, contact] | [owner, that staff member] | [region] | [e.g. while employed + 12 months] | [how it is deleted] |

Keep it current when processing changes. Logs and traces that carry user ids or IP addresses count as personal data - give them a retention period too.
