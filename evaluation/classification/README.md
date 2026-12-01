# Classification evaluation dataset (v1.0.0 — OWNER-VERIFIED)

Synthetic test set for the Sprint 7 artifact-classification pipeline
(`docs/planning/S7_SPEC.md` §5, PD-028 owner-verified test-set protocol).

**Verification record (S7-09): the owner reviewed all 24 draft labels
against the per-entry rationales on 2026-12-01**, cross-checked by an
independent blind audit (a fresh agent labeling from content + taxonomy
definitions only, never the manifest — 23/24 agreement). Verdict: 23
labels confirmed as drafted; one correction, `vendor-proposal-monitoring`
(#10) `report` → `unknown` (a vendor proposal is a bid/offer — no taxonomy
category fits; ambiguous → expected_unknown). Ground truth is frozen at
this verdict and is never adjusted to accommodate model predictions.

**Provenance rule (binding): every file here is original synthetic content,
authored for this dataset.** Nothing was copied from a real organization's
documents, and no real hosts, usernames, credentials, personal data, or
customer identifiers appear anywhere. All content belongs to the invented
"Example Utilities Corp" and its invented systems (hostnames end in
`.example.internal`; URLs point at `example.com`). Generic compliance
vocabulary (access control, audit, retention) is deliberate; no specific
standard's branded text is reproduced.

- `manifest.json` — the strict, loader-validated manifest (one entry per
  artifact: expected label, category, discriminating-feature rationale).
  `verified` is **true** since the owner's 2026-12-01 S7-09 verdict
  (dataset_version `1.0.0`); the metrics runner refuses to compute numbers
  against any unverified manifest (`dataset_not_verified`).
- `artifacts/` — 24 synthetic artifacts in five categories (`realistic`,
  `ambiguous`, `misleading_filename`, `incomplete`, `expected_unknown`),
  each 30–120 lines, each classifiable — or deliberately unclassifiable —
  by its content alone (the filename is a hint the model is told not to
  trust; the `misleading_filename` category exists to exercise exactly
  that).

Categories are flavor tags, not labels: `incomplete` artifacts may still
carry a non-unknown expected label when the surviving head identifies the
genre; the per-entry `rationale` always states the discriminating feature
so the owner's review is a label check, not an archaeology dig.

Synthetic-only evaluation — not demonstrated real-world accuracy.
