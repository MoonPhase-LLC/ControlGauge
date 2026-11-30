# Classification evaluation dataset (DRAFT)

Synthetic test set for the Sprint 7 artifact-classification pipeline
(`docs/planning/S7_SPEC.md` §5, PD-028 owner-verified test-set protocol).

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
  `verified` is **false** until the OWNER has reviewed and corrected the
  labels (S7-09); the metrics runner refuses to compute numbers until then
  (`dataset_not_verified`), and any informal numbers are draft-only.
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
