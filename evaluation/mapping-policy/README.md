# Sprint 9 policy evaluation dataset (DRAFT)

Synthetic-only evaluation -- not demonstrated real-world accuracy.

This directory is the S9-03 DRAFT of the policy-specific mapping
evaluation sample (S9_SPEC section 2.1 item 3). It is DATA, outside
every tree the model-agnostic source guard scans, on the
`evaluation/mapping/` precedent.

**Status: DRAFT (`verified:false`, no provenance pair). The scored
runner refuses this dataset until the owner flips the verification gate
(G2), and the policy labels depend on the PROVISIONAL PD-033 labelling
rule (gate G1) -- see `docs/planning/DECISION_LOG.md` PD-033 and
`OPEN_QUESTIONS.md` C-5.** The env-gated runner does NOT consume this
dataset in Sprint 9; the scored policy run is S9-08, after the owner
verifies.

## What is here

```
manifest.json            strict manifest (extra=forbid), sectioning:"production"
artifacts/realistic/     5 TXT policies + 1 DOCX built from a checked-in JSON source
adversarial/             1 prompt-injection fixture (S8_SPEC section 11 shape)
```

Synthetic only; invented organisation **Example Org** ("the
Organization"); the only domains in the artifact text are
example.com/example.org; no NIST 800-53 prose is copied -- control
identifiers (e.g. `AC-2(3)`) and family names are the interface, not
the source text.

## Ground truth discipline

The schema, the anchor rules, and the report semantics are the ones
documented in `evaluation/mapping/README.md` (anchors, sectioning
modes, split anchors, schema v3). Policy-specific rules:

- **Anchor-based only.** Every expectation carries exactly one
  `anchor` (no `section_index` -- that is refused under `production`
  sectioning). Anchors are authored against the REAL parsers' section
  text: for TXT, single-line spans of the parsed sections; for the
  DOCX, spans of the parsed paragraph text. **CSV/DOCX anchor rule:**
  anchor against the PARSED text, never the raw bytes -- `parse_csv`
  prefixes every row (`Row N: ... | ...`) and `parse_docx` re-joins
  blocks, so a raw-file span generally does not exist in the parsed
  sections.
- **`rationale` on every expectation**: why the label holds under the
  ratified definitions (SUPPORTS / PARTIALLY_SUPPORTS / CONFLICTS_WITH
  / REFERENCES, prompt rule 3) plus PD-033.
- **`semantics: "PD-033"`** tags every label that DEPENDS on the
  provisional rule, so the owner can re-label in bulk at gate G1:
  - SUPPORTS on the family's Policy and Procedures control
    (`AC-1`/`AU-1`/`IA-1`/`CM-1`/`IR-1`) -- the policy-content SUPPORTS
    leg. These rows are SECTION-GRANULAR: one row per production
    section with requirement content (the loader refuses duplicate
    `(section, target)` rows, so per-statement rows cannot be
    expressed).
  - REFERENCES on the governed operational control -- the intent-only
    leg.
  - CONFLICTS_WITH from an exception/waiver clause that contradicts a
    requirement the same document establishes.
  - The incident-response DRAFT's REFERENCES rows on IR-4/IR-6: draft
    prose with unresolved TBDs is intent, not capability evidence, so
    the governed operational controls are intent-only REFERENCES (not
    PARTIALLY_SUPPORTS, which would need direct capability evidence).
  UNTAGGED rows are the ratified-definition ones: the program policy's
  REFERENCES citations (meaningful reference to a relevant document)
  and every unadjudicated pair (no label at all) -- including the
  incident-response DRAFT's IR-1 pair, deferred because whether a DRAFT
  policy with unresolved TBDs establishes policy content for the -1
  control is an owner question (OQ C-5).
- **`unadjudicated`** is used where the document itself defers (the
  incident-response DRAFT's evidence-retention placeholder) or where
  the pair is genuinely ambiguous -- never as a guess.
- **Dual polarity (S8-11 SC-1):** one production section cannot carry
  two dispositions for one base target. The IA policy's requirement
  and its contradicting exception are therefore pinned to DIFFERENT
  production sections by construction, and a test pins that fact.

## The DOCX artifact

`artifacts/realistic/configuration-management-policy.docx` is NOT in
git (no binary fixtures). Its bytes are built deterministically at
load time by `service/tests/mapping_fixtures.py` (`_build_docx`) from
the checked-in JSON source
`artifacts/realistic/configuration-management-policy.docx.json`
(paragraphs + heading levels), then parsed with the REAL `parse_docx`.
The build is byte-deterministic (fixed zip timestamp) and its sha256
lands in the seeded artifact row like any other artifact.

## Owner review pointers

- G1 (policy relationship semantics, OQ C-5): review every
  `semantics: "PD-033"` row -- the rationales state the provisional
  reading each label depends on.
- G2 (dataset verification): the blind-audit packet is the director's;
  after the owner flips `verified`, the scored policy run is S9-08.
