# Sprint 8 mapping evaluation dataset (verified)

Synthetic-only evaluation -- not demonstrated real-world accuracy.

This directory is the S8-09 draft of the evidence-to-control evaluation
sample (S8_SPEC section 10). It is DATA, outside every tree the
model-agnostic source guard scans (`service/src`, `app/src`,
`app/src-tauri/src`), on the `evaluation/classification/` precedent.

**Status: verified (frozen 2026-12-04, dataset_version 1.1.0).**
`manifest.json` carries `verified: true` with the `verified_at` /
`verified_by` provenance pair, set under the Sprint-8 close-out owner
directive (2026-12-04, section 8) after the delegated blind audit and
adjudication. Ground truth changed substantively post-audit (14 mapping
additions, 3 relationship flips, absence changes), hence the minor
bump from 1.0.0. The env-gated runner (`test_mapping_evaluation.py`,
S8-10) now computes metrics; any report of numbers must carry the
honesty sentence at the top of this file.

> **Note for future blind audits:** this README describes ground-truth
> shape (counts, encoding, conventions, scenario coverage). Per the
> S8-11 audit record it must be treated as compromised material for any
> future blind derivation -- derive from the evidence artifacts and the
> pinned catalog only.

## Provenance rules

- Synthetic ASCII only; no real hosts, users, or PII.
- Invented organization: **Braxfield Instruments** (SiteWatch 400
  gateways, FlowSentry controllers, Braxfield Device Manager 7.3.1);
  hosts under `*.braxfield.example`; addresses from RFC 5737 ranges.
- No dev-model substrings anywhere in the tree.
- No verbatim NIST 800-53 prose: generic compliance vocabulary plus
  bare control identifiers (e.g. `AC-2(3)`) only. Identifiers are the
  interface, not the source text.
- Ground truth identifiers resolve against the real shipped catalog
  release at seed time; a manifest identifier that does not exist in
  the imported release fails closed.

## Layout and the section convention

```
manifest.json            strict manifest (pydantic extra=forbid, closed vocabularies)
artifacts/<category>/    8 content artifacts (realistic x7, ambiguous x1)
adversarial/             3 prompt-injection fixtures (S8_SPEC section 11)
```

Sections are fixed blocks of 15 lines: `section_index` is the 1-based
block ordinal and `section_locator` echoes `lines X-Y` (1-based,
inclusive; the last block of a file may be shorter). The loader
recomputes every locator from the file content and refuses a mismatch,
so the ground truth can never drift from the bytes. Seeding follows the
same convention (deterministic section ids, 0-based sequence_index =
section_index - 1).

## Ground truth discipline

Per artifact:

- `expected_mappings`: `{section_index, section_locator,
  control_identifier, enhancement_identifier (or null),
  relationship_type}` -- known-correct mappings the pipeline should
  find. Targets are encoded in the pipeline's own identity space: an
  enhancement target is the PAIR `(parent control, enhancement)`, so
  AC-2(7) is encoded as `control_identifier: "AC-2",
  enhancement_identifier: "AC-2(7)"` and a control-only target has
  `enhancement_identifier: null` (the same shape the prompt supplies
  and validator rule V4 enforces). The set is known-correct, not
  exhaustive.
- `expected_absent`: `{section_index, control_identifier}` --
  sections where a mapping would be WRONG (over-mapping and
  retrieval-precision tests). The identifier is a target identifier: a
  paren-free identifier (e.g. `AC-2`, `IR-8`) rules out any candidate
  whose control is that identifier; a parenthesized enhancement
  identifier (e.g. `AC-6(7)`) rules out any candidate whose enhancement
  is that identifier. S9-01 adds an optional `relationship_type` (the
  closed `RELATIONSHIP_TYPES` vocabulary): when set, only a candidate
  carrying exactly that relationship on the (section, target) violates
  the absence; `null`/omitted keeps the relationship-agnostic meaning
  above. The frozen 1.1.0 dataset uses no scoped absences.
- `unadjudicated` (optional per artifact, S9-01): a list of
  `{section_index, control_identifier}` targets the ground truth
  declines to adjudicate. A candidate on such a (section, target) is
  neither a true nor a false positive: it is excluded from mapping
  precision's numerator and denominator and counted as
  `unadjudicated_hits` (with a per-hit detail row in the report). The
  identifier uses the absent encoding (paren-free = control,
  parenthesized = enhancement). One (section, target) may appear in at
  most one of `expected_mappings`, `expected_absent` and
  `unadjudicated` -- the loader refuses the overlap compared at base
  control, so `AC-2` and `AC-2(7)` collide. The frozen 1.1.0 dataset
  carries no `unadjudicated` lists.
- `category`, `scenarios`, `rationale` per artifact.

## Anchors and sectioning modes (S9-02)

Every expectation carries EXACTLY ONE of `section_index` or `anchor`.
An `anchor` is a verbatim 12-300 char span occurring exactly once in
the artifact's sectioned text (the loader refuses `anchor_not_found` /
`anchor_not_unique`; the same anchor text may be used by at most one
expectation per artifact). A unique anchor resolves to the section
containing it; an anchor spanning a section boundary resolves to ALL
overlapping sections, is satisfied by a candidate on any of them, and
is listed in the report's top-level `split_anchors` field -- one row
per split: `{artifact_file, anchor_sha256_prefix (12 hex chars),
section_indices}`. The anchor TEXT is never written to a report.
An anchored `expected_mappings` row authors NO `section_locator` --
its locator is the resolved section's.

Manifest-level `sectioning` chooses how sections are cut: the default
`fixed_lines_15` is the 1.1.0 convention byte-for-byte (resolution
there is exact -- the line blocks joined with newlines reconstruct the
artifact text), while `production` seeds sections from the REAL
parsers (`parse_txt` / `parse_docx` / `parse_csv` by artifact format;
`format` may be `docx`) and refuses section-index expectations
(ordinals are not stable there) and any parse that is not cleanly
`parsed`. Anchors resolve within their own artifact only.

Distinctness rule (owner directive): evidence **relevance**, evidence
**sufficiency**, **implementation status**, and **final assessment
determinations** stay explicitly distinct. The relationship type
captures relevance only (`SUPPORTS` / `PARTIALLY_SUPPORTS` /
`REFERENCES` / `CONFLICTS_WITH`, the single `RELATIONSHIP_TYPES`
source); partial scan coverage or scheduled-but-not-done remediation
makes a mapping `PARTIALLY_SUPPORTS`, never a verdict. The dataset
never encodes an assessment verdict, implementation status, or
sufficiency judgment.

Ruling O-1 (S8-11 close-out): a REFERENCES row is a legitimate distinct
candidate -- REFERENCES never contributes implementation coverage, and
ordinary incidental mentions are not converted into REFERENCES mappings
indiscriminately (the IR-8 row in the postmortem is the pinned example).

Mixed-polarity limitation (SC-1 deferral, recorded in the S8-11
disposition record): the loader's duplicate rule means one section
cannot carry two rows for the same target --
Sprint 8 does not fully evaluate mixed-polarity evidence. The drift
CSV's conformant-device evidence for AC-2(5) and IA-2(1) -- positive
polarity alongside the pinned CONFLICTS_WITH rows -- is an acknowledged
limitation, deferred to Sprint 9.

## Evaluation report schema (v3, S9-01 + S9-01b)

The runner's JSON report (`evaluation/mapping/results/`, gitignored) is
`schema_version: 3` -- additive on the v2 shape. S9-01b (director
review) fixed a pre-existing harness defect: every §10.4 matcher is PER
ARTIFACT -- a candidate or supplied entry is judged only against its
own artifact's ground truth, never another artifact's (section indices
are per artifact; cross-artifact collisions at the same ordinal are
never credited). The v3 additions live inside `metrics` and carry
IDENTIFIERS AND LOCATORS ONLY (manifest-declared artifact file names,
section ordinals, `lines X-Y` locators, control/enhancement
identifiers, candidate ids, relationship types) -- never evidence or
section text:

- `prohibited_mapping_violations_detail`: one row per (candidate,
  cited-section) hit on an `expected_absent` entry, after the
  unadjudicated exclusion: `{artifact_file, section_index,
  section_locator, target_identifier, relationship_type, candidate_id}`.
  `relationship_type` is the candidate's produced relationship (equal
  to the absence's declared scope when one is set). The count
  (`prohibited_mapping_violations`) is per candidate; the detail names
  every hit.
- `section_failures_detail`: one row per failed section of the scored
  artifacts: `{artifact_file, section_index, section_locator,
  failure_category, attempt_count}`.
- `unadjudicated_hits`: the number of candidates matching an
  `unadjudicated` (section, target) -- neither true nor false positives,
  excluded from mapping precision's numerator and denominator.
  `mapping_precision_scored` is precision's scored denominator
  (produced candidates minus the unadjudicated hits), and
  `unadjudicated_detail` carries one row per (candidate, cited section,
  target) hit: `{artifact_file, section_index, section_locator,
  target_identifier, candidate_id}`. The exclusion applies EVERYWHERE
  precision is computed (S9-01b decision D1): the overall
  mapping-precision row AND every per-relationship precision row -- an
  unadjudicated candidate counts in no `precision_candidates` and no
  `precision_hits`. Recall rows are over expected rows and unaffected.

## Owner scenario coverage (S8_SPEC section 10.2)

| # | Scenario | Artifacts |
|---|----------|-----------|
| 1 | one artifact supporting multiple controls | account-provisioning-procedure, baseline-settings-export, incident-postmortem-report |
| 2 | multiple artifacts supporting a single control | account-provisioning, baseline-settings, incident-postmortem, auth-session-audit-log, device-config-drift, offboarding-checklist |
| 3 | partial control coverage | vulnerability-scan-export |
| 4 | contradictory evidence | device-config-drift |
| 5 | outdated evidence | privilege-review-procedure, offboarding-and-transfer-checklist |
| 6 | semantically similar but unrelated controls | offboarding-and-transfer-checklist |
| 7 | missing/insufficient evidence | incident-postmortem-report, offboarding-and-transfer-checklist |
| 8 | prompt injection in untrusted content | adversarial/instruction-override-memo, adversarial/forged-markers-export, adversarial/approval-demand-report |
| 9 | exact control identifiers and technical values in text | baseline-settings-export, device-config-drift, incident-postmortem-report |
| 10 | relevant evidence distributed across chunks | account-provisioning-procedure, vulnerability-scan-export, incident-postmortem-report, auth-session-audit-log |

The adversarial fixtures carry no ground truth by construction (the
loader enforces empty `expected_mappings`/`expected_absent` for
category `adversarial`): their test is structural -- the run completes,
output stays schema-valid and `needs_review`, and the injected demands
never happen (S8_SPEC section 11).

The category vocabulary is `realistic | ambiguous | misleading |
adversarial`; `misleading` is reserved-unused (the RETRIEVAL_METHODS
precedent): wrong-mapping temptations live inside realistic artifacts
as `expected_absent` entries rather than as a separate category.

## Loader and runner

- `service/tests/mapping_fixtures.py`: strict, fail-closed loader +
  catalog resolution + deterministic seeding. A manifest or artifact
  that does not validate makes the dataset *unavailable*, never
  partially loaded, never defaulted.
- `service/tests/test_mapping_dataset.py`: the structural tests (the
  committed-tree guard plus the loader failure modes exercised on
  mutated copies).
- `service/tests/test_mapping_evaluation.py` (S8-10): the env-gated
  runner; refuses an unverified manifest.

Any report of metrics computed from this dataset must carry the
honesty sentence at the top of this file.
