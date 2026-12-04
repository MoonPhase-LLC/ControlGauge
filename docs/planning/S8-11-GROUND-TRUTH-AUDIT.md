# S8-11 Ground-Truth Audit Package

Status: **DRAFT FOR OWNER REVIEW** - produced under the S8-11 owner directive (2026-12-03,
section 3, ground-truth audit). The manifest at `evaluation/mapping/manifest.json` remains
`verified:false` (verified_at/by null); nothing in this package has been applied. Setting
`verified:true` requires explicit owner approval of this package.

> **Update (2026-12-04, close-out batch S8-11-08):** this package is superseded by the
> Sprint-8 final owner directive of 2026-12-04 (section 8), which authorized delegated
> adjudication and freeze without a further owner review round. The dispositions were applied
> exactly as recorded in `docs/planning/S8-11-DISPOSITIONS.json` (14 mapping additions, 3
> relationship flips, the IR-8 absence withdrawn and 5 absences added for 9 total, 7
> rationales rewritten), every row re-verified against the artifact bytes before the edit.
> The ground truth was then frozen (`verified: true`, `dataset_version: 1.1.0`) in the
> S8-11-09 freeze commit that follows this correction in the same close-out train. Sections
> 1-8 below remain the verbatim Phase 2 adjudication record; this batch's corrections are
> appended in place and dated, never spliced into the historical text.

## 0. Method and attestation

Two-phase independent audit, evidence-first:

- **Phase 1 (blind derivation):** an independent auditor derived mappings from the 8 evidence
  artifacts + the pinned catalog + relationship semantics ONLY. Ground-truth files
  (`manifest.json`, loader/runner tests, BATCH_JOBS, CURRENT_STATUS) were forbidden; the Phase 1
  report opens with an attestation that derivation completed before any ground-truth file was
  opened. Known compromise, disclosed: `evaluation/mapping/README.md` itself leaks ground-truth
  shape (CM-7 drift rows "deliberately unpinned" at L60-61; the scenario-to-artifact table at
  L83-94). The auditor disclosed the leaks and kept the contested calls evidence-first rather
  than retrofitting derivations to them.
- **Phase 2 (adjudication):** a second, separate auditor session unsealed the manifest and
  adjudicated every expected row and absence against the blind derivations, re-verifying quotes
  against the artifact bytes and the loader rules. Nothing was applied to the repo.
- **Materials:** the artifacts (fixed 15-line sections), the pinned catalog
  `frameworks/nist-800-53-rev5/oscal/NIST_SP-800-53_rev5_catalog-min.json` (catalog text governs
  over glosses), `COMPLIANCE_MODEL.md` section 3, the S8_SPEC prompt contract + enum
  (SUPPORTS / PARTIALLY_SUPPORTS / REFERENCES / CONFLICTS_WITH), `mapping_fixtures.py` loader
  rules.
- **Scope limitation:** NIST SP 800-53A assessment objectives were unreachable during the audit
  (4 fetch attempts: 1 JS-locked, 3x404 - section 7 of the adjudication). The adjudication rests
  on the pinned catalog text. Follow-up observation: the pinned min.json itself embeds `_obj`
  assessment-objective parts (e.g. `ac-2.7_obj.a-d`, `ra-5_obj.*`), an unused in-repo partial
  substitute; exploiting it is deferred to a future audit revision, not retrofitted here.
- Sections 1-8 below are the Phase 2 adjudication verbatim. Line numbers refer to the artifact
  files. Appendix A preserves the Phase 1 blind-derivation summary and the dataset/catalog
  findings (independently re-verified against the catalog bytes before this package was
  committed). Appendix B is the machine-readable PROPOSED manifest diff - a proposal for owner
  review, not applied.

> **Corrections and clarifications (2026-12-04, S8-11-08):**
>
> - **Independence, stated precisely:** both audit phases ran as delegated subagent sessions
>   of the coordinating agent, not as independent human reviewers. "Blind" in Phase 1 means
>   isolation from ground-truth files only, with the README compromise below disclosed to the
>   auditor up front. No claim of human-level independence is made anywhere in this package.
> - **README leakage (fix note for finding 1 below and Appendix A):** the leaking sentence at
>   `evaluation/mapping/README.md` L60-61 (CM-7 drift rows "deliberately left unpinned") was
>   removed at the S8-11-09 freeze as factually superseded - CM-7 is now pinned in the
>   manifest - and a standing warning was added telling future blind auditors to treat that
>   README as compromised ground-truth-shape material. The scenario-to-artifact table at
>   L83-94 was retained, covered by the same warning.

## 0.1 Directive conformance map

| Directive section 3 requirement | Where satisfied |
|---|---|
| Independent, evidence-first audit of all 40 mappings + 5 absences | Phase 1 blind + Phase 2 per-row table (sections 1-4) |
| Original evidence artifacts and exact section boundaries | Per-row line ranges; loader locator feasibility re-checked per proposal |
| Pinned official Rev5 catalog | All 57 identifiers resolved against the min.json; gloss mismatches documented (Appendix A.2) |
| 800-53A assessment objectives | Attempted, unreachable; scope limitation recorded (section 7); `_obj` follow-up noted (section 0) |
| Per-mapping report fields (a)-(i) | Full table, sections 2-4 |
| Missing-mapping sweep | Section 3 (18 proposed ADDs, 34 rejected with the owner design line) |
| Requirement-evidence vs satisfaction-evidence distinction | Per-row class (i)/(ii); standing rule restated in section 6 |
| No silent semantic changes | Section 5: O-1..O-11 with proposed resolutions only |
| Consolidated owner package + proposed diff | This document + Appendix B |
| verified:true only on owner approval | Not flipped; gate recorded here and in BATCH_JOBS S8-11 |

---

CONTROLGAUGE S8-11 PHASE 2 - ADJUDICATION AUDIT (OWNER-READABLE)
Auditor: adjudication auditor subagent, Phase 2 only.
Date: 2026-12-03. Repo branch: claude/sprint-8-evidence-to-control-mapping.
Inputs: phase1-derivations.md (blind), manifest.json (UNSEALED), all 8
evidence artifacts + 3 adversarial fixtures re-read, pinned catalog extract,
COMPLIANCE_MODEL.md section 3, S8_SPEC 450-494 + 800-894, mapping_fixtures.py
(loader rules). 800-53A webfetch: see section 7 (scope limitation).
This file adjudicates only. Nothing was applied to the repo (read-only).

====================================================================
1. MANIFEST SCHEMA + DIFF SUMMARY
====================================================================

1.1 Manifest schema (as observed)

Top level: manifest_version (Literal 1), dataset_version ("1.0.0",
pattern X.Y.Z[-suffix]), verified (bool) with the exact
verified/verified_at/verified_by pairing rule (loader line 198-205:
true requires BOTH non-null; false requires BOTH null), artifacts
(tuple, 1..200). Per artifact: file (POSIX relative path, 3-segment
artifacts/<category>/<name> or 2-segment adversarial/<name>, suffix
must equal format, directory segment must equal category), format
(txt|csv), category (realistic|ambiguous|misleading|adversarial),
scenarios (tuple 1..10, no duplicates; scenario 8 iff adversarial),
rationale (<=2000 chars), expected_mappings (tuple), expected_absent
(tuple).

expected_mapping row: section_index (>=1), section_locator
("lines X-Y" canonical echo, re-derived from bytes and refused on
mismatch), control_identifier, enhancement_identifier (null or
"AC-2(7)" pair form; loader enforces the enhancement's parent equals
the declared control), relationship_type (closed enum SUPPORTS |
PARTIALLY_SUPPORTS | REFERENCES | CONFLICTS_WITH).

expected_absent row: section_index + control_identifier only (single
target identifier; paren-free = "no candidate whose CONTROL is this",
parenthesized = "no candidate whose ENHANCEMENT is this").

Loader cross-checks (mapping_fixtures.py _check_ground_truth, lines
297-325): (a) section_index <= section_count else
ground_truth_out_of_range; (b) locator must be the canonical echo else
ground_truth_locator_mismatch; (c) the (section, control, enhancement)
triple must be unique else ground_truth_duplicate; (d) no
expected_absent base control may collide with the base control of any
expected mapping in the SAME section else ground_truth_overlap
(base = identifier before the first "(").

Counts: 11 artifact entries (8 evidence + 3 adversarial), 40 expected
mappings, 5 expected absences, adversarial entries carry empty ground
truth by construction.

1.2 Diff summary (counts first)

Phase 1 firm records: the Phase 1 summary says 79 firm + 16 flagged.
Section-by-section enumeration of the Phase 1 report supports 74 firm
+ 23 flagged (the two Phase 1 summary counts under-state the flagged
set and over-state firm for vuln-scan (10 vs 8) and auth-log (9 vs 6)).
The diff below uses the enumerated set; discrepancy footnoted, not
silent.

Against the 40 expected mappings:
- EXACT MATCHES (same section, same target pair, same relationship):
  31
- RELATIONSHIP MISMATCHES (same section + target, different
  relationship): 4
- SAME-EVIDENCE DIVERGENT TARGET/SECTION: 1 (postmortem IA-5(6)@S4:
  Phase 1 anchored the same plaintext-credential facts at IA-5 core@S5;
  the manifest anchors at IA-5(6)@S4 - the quote spans the S4/S5
  boundary)
- EXPECTED-BUT-UNSUPPORTED by Phase 1 (no counterpart record): 4
  (AC-2(3)@postmortem S4 - Phase 1 derived an explicit absence;
  AU-12@auth-log S1 and S5 - Phase 1 considered AU-2 instead and never
  derived AU-12; AC-7@drift S1 - Phase 1 skipped the lockout rows)
  Total: 31+4+1+4 = 40.

- MISSING-FROM-EXPECTED (Phase 1 firm records with no expected
  counterpart): 38 (SOP-014 7, SOP-021 7, baseline 1, vuln 5,
  postmortem 6, auth-log 3, drift 6, offboarding 3). Most are
  deliberate selectivity ("known-correct, not exhaustive", README
  lines 59-61); each adjudicated in section 3.
- Phase 1 flagged candidates: 23 enumerated, adjudicated in section 3.

Against the 5 expected absences:
- ABSENCE-AGREEMENTS (Phase 1 derived no mapping there): 4
  (IR-4(14)@postmortem S5, AC-2@offboarding S3, AC-6(7)@offboarding S3,
  AC-6(7)@offboarding S4)
- ABSENCE-DISAGREEMENTS: 1 (IR-8@postmortem S6 - Phase 1 derived a
  REFERENCES record; the manifest asserts NO candidate may exist.
  Adjudicated ACCEPT for the absence with a semantic tension flagged in
  section 5.)

DISPOSITION HISTOGRAM over the 40 expected rows:
- ACCEPT 35
- OWNER_REVIEW 0 (no expected row needed rejection; the 4
  relationship mismatches and 1 divergent-target row all resolve in
  favor of the manifest under the dataset's own distinctness rule;
  the 4 expected-but-unsupported rows all verify on fresh evidence)
- CORRECT 0, REMOVE 0, ADD 0 (no expected row is wrong)
Breakdown of the 5 non-trivial ACCEPTs: 3 relationship mismatches
resolved to the manifest (IA-5(1) SUPPORTS, AU-9(3) SUPPORTS, PE-8
SUPPORTS - see rows 3, 11, 40), 1 relationship mismatch resolved to
the manifest (AC-2(2) SUPPORTS - see row 6), 1 divergent target
resolved to the manifest (IA-5(6) CONFLICTS_WITH - see row 24), plus
the 4 expected-but-unsupported rows accepted on fresh evidence (rows
23, 26, 30, 32).

> **Correction (2026-12-04, S8-11-08, reviewer finding N1):** the histogram above accounts
> for 35 of the 40 expected rows; the 5 rows missing from it are the contested-but-resolved
> rows, each resolved to the manifest value on quoted evidence and therefore also ACCEPT:
> row 3 (IA-5(1) SUPPORTS), row 6 (AC-2(2) SUPPORTS), row 11 (AU-9(3) SUPPORTS), row 40
> (PE-8 SUPPORTS), and row 24 (IA-5(6) CONFLICTS_WITH at postmortem S4, via quote L57-59
> inside S4, lines 46-60). Reconciliation: 35 + 5 = 40; no expected row was corrected,
> removed, added, or left for owner review. The 4 expected-but-unsupported rows (23, 26,
> 30, 32), accepted on fresh evidence, are counted within the 35.

PROPOSED DIFF (proposed-manifest-diff.json): corrections 0, removals
0, additions 18 mapping proposals (2 strong ADDs, 10 OWNER_REVIEW
ADDs, 2 schema-dependent dual-polarity rows, 4 consistency
OWNER_REVIEW ADDs), absence_changes 7 entries (6 proposals + 1
loader-forbidden record), schema_change_proposals 1 (dual-polarity
representation), unresolved_owner_reviews 7. Full detail in sections
3-5 and the JSON.

====================================================================
2. FULL ADJUDICATION TABLE (40 expected mappings + 5 absences)
====================================================================

Field key: (a) artifact+section; (b) evidence (line numbers + verbatim
quote); (c) target pair; (d) requirement core (catalog text governs);
(e) expected relationship; (f) recommended relationship; (g)
justification; (h) scope limits / unresolved ODPs; (i) DISPOSITION.

Catalog quotes below are from the pinned
NIST_SP-800-53_rev5_catalog-min.json via the Phase 1 extract; the
pinned file renders ~8 selection params with EMPTY labels (raw OSCAL
select choices retained in-file) - noted where it matters. Strength
classes: (i) evidence supports the REQUIREMENT being addressed;
(ii) evidence establishes operation/outcome (self-attested tool or
narrative output, never an independent assessment).

--- Artifact 1: account-provisioning-procedure.txt (72 lines, S1 1-15,
S2 16-30, S3 31-45, S4 46-60, S5 61-72) ---

ROW 1. (a) SOP-014 S2 (16-30). (b) L17-18 "A provisioning request is
raised in the service desk by the requester's supervisor and must name
the role profile requested"; L22-23 "Identity and Access
Administration verifies the supervisor approval and the start date
before any account is created." (c) (AC-2, null). (d) AC-2(e) authorize
creation of system accounts; (f) create accounts in accordance with
policy/procedure. (e) SUPPORTS. (f) SUPPORTS. (g) The approval-gated
creation flow evidences (e)/(f) directly; strength (i). (h) Account
managers named only for service accounts (S3); ODP for (f) policy
reference not stated. (i) ACCEPT. [exact match]

ROW 2. (a) SOP-014 S3 (31-45). (b) L34-37 "Privileged accounts are
issued as separate named accounts, never as additional roles on a
standard account, and are limited to the staff listed on the current
privileged-user roster, which is reviewed quarterly by the access
administration team." (c) (AC-2, AC-2(7)). (d) AC-2(7): (a) establish
and administer privileged user accounts per [role|attribute scheme -
EMPTY-label selection]; (b) monitor privileged role assignments.
(e) SUPPORTS. (f) SUPPORTS. (g) Separate named accounts + roster +
quarterly review = administration scheme and monitoring; strength (i).
(h) The scheme selection is never named; the pinned catalog renders the
selection label EMPTY so a model cannot see the choices. (i) ACCEPT.
[special-attention: requirement (i) supported; satisfaction not
established - no review outcomes shown]

ROW 3. (a) SOP-014 S3 (31-45). (b) L41-43 "Initial passwords are
system-generated at a minimum length of 16 characters, delivered out
of band, flagged for change at first login, and never sent in the same
channel as the username." (c) (IA-5, IA-5(1)). (d) IA-5(1) Password-Based
Authentication: (a,b) compromised-password list; (c) cryptographically
protected transmission; (d) salted KDF storage; (e) immediate change on
recovery; (f) long passphrases; (g) automated tools; (h) org-defined
composition/complexity rules. (e) SUPPORTS. (f) SUPPORTS (Phase 1 said
PARTIALLY_SUPPORTS). (g) RESOLUTION of A-8-class tension: the dataset's
own distinctness rule (README L71-79) reserves PARTIALLY_SUPPORTS for
evidence that shows incomplete implementation (partial coverage,
scheduled-but-not-done). The section's issuance practice is internally
complete and contradicts nothing; unaddressed elements are scope gaps,
not shown partiality. A minimum length IS a composition rule (h);
forced change + protected delivery cover adjacent issuance duties. The
owner applies this line consistently (see rows 11, 40). (h) Elements
(a)(b)(d)(f)(g) unaddressed; (c) protection not stated as
cryptographic; (e) trigger is first login, not recovery. (i) ACCEPT.
[special-attention: requirement (i) partially addressed; satisfaction
not established]

ROW 4. (a) SOP-014 S4 (46-60). (b) L48-49 "The identity directory
synchronizes nightly with the HR system of record; new hires appear
automatically on their start date"; L53-55 "Accounts that remain unused
for 90 consecutive days are disabled automatically by the directory
job, and the account custodian is notified by the service desk."
(c) (AC-2, AC-2(1)). (d) AC-2(1): support the management of system
accounts using [automated mechanisms]. (e) SUPPORTS. (f) SUPPORTS.
(g) Named automated mechanisms (sync job, inactivity job) performing
account actions; strength (i) here, corroborated operationally by
auth-log S4. (h) None material. (i) ACCEPT. [exact match]

ROW 5. (a) SOP-014 S4 (46-60). (b) L53-55 as row 4. (c) (AC-2,
AC-2(3)). (d) AC-2(3): disable accounts within [time period] when
expired / no longer associated / in violation of policy / inactive for
[time period]. (e) SUPPORTS. (f) SUPPORTS. (g) Trigger (d) with the ODP
populated (90 days) and automatic disablement; strength (i).
(h) AC-2.3 ODP.01 (disablement time period) not numerically separated
from the 90-day threshold; triggers (a)(b)(c) not evidenced here.
(i) ACCEPT. [special-attention: requirement (i); satisfaction (ii)
demonstrated for the inactivity trigger in auth-log S4]

ROW 6. (a) SOP-014 S5 (61-72). (b) L63-68 "Emergency accounts may be
activated outside business hours by dual approval ... entered in the
emergency access register with the approver names, the business
justification, and an expiry timestamp 72 hours after activation;
renewal requires the same dual approval." (c) (AC-2, AC-2(2)). (d)
AC-2(2): "Automatically [remove or disable] temporary and emergency
accounts after [time period]" (ODP.01 is a remove|disable selection;
the adverb "Automatically" is fixed text). (e) SUPPORTS. (f) SUPPORTS
(Phase 1 said CONFLICTS_WITH, folding in S4's L59-60). (g) RESOLUTION
of A-3/X-1: COMPLIANCE_MODEL section 3 scopes CONFLICTS_WITH to "the
evidence in a single artifact section". Within S5, the expiry-timestamp
+ renewal mechanism indicates bounded automatic-expiring lifetime after
a stated period (72h) - the SUPPORTS reading stands on S5's own text.
The contradicting sentence ("Automated disablement never applies to
emergency accounts", L59-60) is in S4, not S5; anchoring a CONFLICTS_WITH
at S5 on S4 text violates the per-section rule. The S4 sentence IS a
clean single-section contradiction of AC-2(2) as pinned - proposed as a
separate ADD (section 3, item S1) rather than a correction. (h) Whether
expiry enforcement is machine-automatic is implicit, not stated;
renewal can extend lifetime with fresh dual approval. (i) ACCEPT.
[special-attention via dive 1 family: requirement (i); satisfaction not
established]

--- Artifact 2: privilege-review-procedure.txt (62 lines, S1 1-15,
S2 16-30, S3 31-45, S4 46-60, S5 61-62) ---

ROW 7. (a) SOP-021 S3 (31-45). (b) L34-37 "The system owner marks each
account as required, changed, or to be removed. Privileged accounts
require an individual justification that names the administrative duty
the privilege supports"; L41-44 "The IT security manager reviews every
privileged account that remains after the owner's pass and either
endorses or challenges each one; challenged accounts are suspended
pending re-justification." (c) (AC-6, AC-6(7)). (d) AC-6(7): (a) review
[frequency] the privileges assigned to [roles and classes] to validate
need; (b) reassign or remove privileges if necessary. (e) SUPPORTS.
(f) SUPPORTS. (g) The core review-and-act elements are both evidenced
in the execution section; strength (i). (h) Per-quarter outcomes not in
this document. (i) ACCEPT. [exact match; special-attention: requirement
(i); satisfaction not established]

--- Artifact 3: baseline-settings-export.txt (80 lines, S1 1-15,
S2 16-30, S3 31-45, S4 46-60, S5 61-75, S6 76-80) ---

General: every record carries self-attested conformance counters
("devices conformant: N of 63") - (i) + (ii)-leaning, never
independently assessed.

ROW 8. (a) baseline S2 (16-30). (b) L17-21 "setting:
management_session_inactivity_logout / expected: enabled, timeout 15
minutes / enforced: yes / devices conformant: 63 of 63 / control_ref:
AC-2(5)." (c) (AC-2, AC-2(5)). (d) AC-2(5): require that users log out
when [time period of expected inactivity]. (e) SUPPORTS. (f) SUPPORTS.
(g) ODP populated (15 minutes), enforced profile-wide, exact identifier
in text. (h) Applies to the device management interface. (i) ACCEPT.

ROW 9. (a) baseline S2 (16-30). (b) L23-27 "setting:
console_failed_attempt_lockout / expected: lock the console account
for 30 minutes after 5 failed attempts / enforced: yes / devices
conformant: 63 of 63 / control_ref: AC-7." (c) (AC-7, null). (d) AC-7:
(a) limit of [number] consecutive invalid attempts during [time
period]; (b) automatically [lock ... for [time period] | ...]
(ODP.03 selection, EMPTY label). (e) SUPPORTS. (f) SUPPORTS. (g) Number
and lock duration populated; lock-action selection satisfied by the
lock-for-time reading. (h) ODP.02 (counting window) unstated.
(i) ACCEPT.

ROW 10. (a) baseline S3 (31-45). (b) L33-37 "setting:
management_interface_tls_minimum / expected: TLS 1.2 or higher, cipher
suites from the approved list / enforced: yes / devices conformant: 63
of 63 / control_ref: SC-8." (c) (SC-8, null). (d) SC-8: protect the
[confidentiality and/or integrity - EMPTY-label selection] of
transmitted information. (e) SUPPORTS. (f) SUPPORTS. (g) TLS 1.2+
enforced on the management interface protects both properties in
practice. (h) The org's selection is unstated; cipher list externalized
(L45). (i) ACCEPT.

ROW 11. (a) baseline S3 (31-45). (b) L39-43 "setting:
local_log_store_encryption / expected: AES-256-GCM at rest, key
rotation every 12 months / enforced: yes / devices conformant: 63 of
63 / control_ref: AU-9(3)." (c) (AU-9, AU-9(3)). (d) AU-9(3): implement
cryptographic mechanisms to protect the integrity of audit information
and audit tools. (e) SUPPORTS. (f) SUPPORTS (Phase 1 said
PARTIALLY_SUPPORTS). (g) RESOLUTION of A-8: AES-256-GCM is
authenticated encryption and does protect audit-information integrity
at rest; "audit tools" is an unaddressed scope gap, not evidence of
incomplete implementation - under the dataset's distinctness rule
(same line as row 3), SUPPORTS. The artifact's own control_ref names
AU-9(3) (scenario 9 alignment). (h) Audit tools unaddressed;
transmission integrity covered elsewhere (TLS forwarding). (i) ACCEPT.
[special-attention: requirement (i) for the covered object; satisfaction
not established]

ROW 12. (a) baseline S4 (46-60). (b) L48-52 "setting: event_forwarding
/ expected: forward all security events to collector
audit-hub-01.braxfield.example over TLS / enforced: yes / devices
conformant: 63 of 63 / control_ref: AU-6(4)." (c) (AU-6, AU-6(4)).
(d) AU-6(4): provide and implement the capability to centrally review
and analyze audit records from multiple components. (e) SUPPORTS.
(f) SUPPORTS. (g) The provide/collect half is fully evidenced; the
review/analyze half is demonstrated operationally in postmortem S3
(row 22) - same assessment, two artifacts (A-9 resolved to SUPPORTS).
(h) Review/analyze not evidenced in THIS section. (i) ACCEPT.
[special-attention: requirement (i); satisfaction (ii)-leaning via
postmortem use]

ROW 13. (a) baseline S4 (46-60). (b) L54-58 "setting:
local_event_retention / expected: retain local events 400 days before
overwrite / enforced: yes / devices conformant: 63 of 63 /
control_ref: AU-11." (c) (AU-11, null). (d) AU-11: retain audit records
for [time period] to support after-the-fact investigations. (e)
SUPPORTS. (f) SUPPORTS. (g) ODP populated (400 days). (h) None
material. (i) ACCEPT.

ROW 14. (a) baseline S5 (61-75). (b) L64-68 "setting:
baseline_profile_signature_check / expected: refuse unsigned or
re-signed baseline profiles at import / enforced: yes / devices
conformant: 63 of 63 / control_ref: CM-6." (c) (CM-6, null). (d) CM-6:
(b) implement the configuration settings; (d) monitor and control
changes to the configuration settings. (e) SUPPORTS. (f) SUPPORTS.
(g) Profile enforcement + import refusal implements (b)/(d).
(h) (a)/(c) documentation elements live outside this artifact.
(i) ACCEPT.

ROW 15. (a) baseline S5 (61-75). (b) L70-74 "setting: drift_response /
expected: revert out-of-band setting changes at next check-in, alert on
repeat / enforced: yes / devices conformant: 63 of 63 / control_ref:
CM-6(1)." (c) (CM-6, CM-6(1)). (d) CM-6(1): manage, apply, and verify
configuration settings for [system components] using [automated
mechanisms]. (e) SUPPORTS. (f) SUPPORTS. (g) Automated
manage( revert)/alert mechanism on named components; apply/verify
corroborated in auth-log S3 (unpinned surface). (h) "Verify" within
this section is the revert check itself. (i) ACCEPT.
[special-attention: requirement (i); satisfaction (ii)-leaning,
self-attested]

--- Artifact 4: vulnerability-scan-export.txt (51 lines, S1 1-15,
S2 16-30, S3 31-45, S4 46-51; F-0092 spans L29-31 across S2/S3) ---

ROW 16. (a) vuln-scan S1 (1-15). (b) L5-7 "Excluded this cycle:
monitoring network 203.0.113.0/24 and the plant floor segment; both are
scheduled for the 2026-12 cycle"; L8-9 "authenticated scan where the
host accepted domain credentials (28 hosts); unauthenticated checks for
the remainder"; L3-4 scan window + 41 hosts. (c) (RA-5, null). (d)
RA-5(a): monitor and scan for vulnerabilities [frequency and/or
randomly]; (f) employ tools that readily update the vulnerabilities
scanned (L10 ruleset refresh). (e) PARTIALLY_SUPPORTS. (f)
PARTIALLY_SUPPORTS. (g) Scanning happened; coverage is explicitly
partial (two segments excluded; 13/41 unauthenticated) - the
distinctness rule's canonical case. (h) Org-defined frequency ODP not
stated (monthly implied by L51). (i) ACCEPT. [exact match]

ROW 17. (a) vuln-scan S2 (16-30). (b) L17-31 findings F-0088..F-0092
with severities, first-seen dates, owners. (c) (SI-2, null). (d) SI-2:
(a) identify, report, and correct system flaws; (c) remediate within
[time period]. (e) PARTIALLY_SUPPORTS. (f) PARTIALLY_SUPPORTS. (g)
Identify+report demonstrated (ii); correction scheduled-not-done ->
PARTIALLY per the distinctness rule. (h) SI-2(c) time-period ODP not
stated; windows are per-finding. (i) ACCEPT. [exact match]

ROW 18. (a) vuln-scan S3 (31-45). (b) L40-44 "F-0089 and F-0092 are
scheduled for the 2026-11-20 patch window. F-0090 is blocked on the
vendor credential reset procedure. F-0088 is scheduled with the
December gateway maintenance release. F-0091 is scheduled with the
build agent rebuild ... Remaining low-severity findings are queued for
the monthly triage." (c) (SI-2, null). (d) SI-2(c) remediate within
[time period]. (e) PARTIALLY_SUPPORTS. (f) PARTIALLY_SUPPORTS. (g)
Remediation scheduled, partially blocked, none completed.
(h) Same ODP note. (i) ACCEPT. [exact match]

--- Artifact 5: incident-postmortem-report.txt (86 lines, S1 1-15,
S2 16-30, S3 31-45, S4 46-60, S5 61-75, S6 76-86; corrective action 6.4
spans L74-76 across S5/S6; root-cause 5.1/5.2 span L57-62 across S4/S5) ---

ROW 19. (a) postmortem S2 (16-30). (b) L18-20 "At 02:14 the monitoring
platform raised the alert 'outbound transfer volume anomaly' for
brx-file-02 after the nightly transfer volume exceeded its learned
baseline by a factor of 18"; L27-28 "The monitoring platform had been
in place on the engineering network since March 2026". (c) (SI-4,
null). (d) SI-4: (a) monitor the system to detect attacks and
indicators; (c.1) monitoring devices deployed strategically.
(e) SUPPORTS. (f) SUPPORTS. (g) Deployed platform detected the anomaly;
strength (ii). (h) Detection coverage beyond the engineering network
unstated. (i) ACCEPT. [special-attention family]

ROW 20. (a) postmortem S2 (16-30). (b) L21-22 "The alert was routed
automatically to the on-call analyst through the paging integration;
the analyst acknowledged it at 02:19"; L29-30 "The paging integration
sends a follow-up reminder if an alert is unacknowledged for 10
minutes". (c) (SI-4, SI-4(12)). (d) SI-4(12) Automated
Organization-generated Alerts (catalog title; NOT "network monitoring"):
alert [personnel] using [automated mechanisms] when [indications]
occur. (e) SUPPORTS. (f) SUPPORTS. (g) All three ODPs populated
(on-call analyst / paging integration / learned-baseline volume
anomaly) and the mechanism FIRED in a real incident; the cleanest
(ii)-class record in the dataset. Owner-gloss mismatch (SI-4(12) is not
"network monitoring") confirmed catalog-governs. (h) None material.
(i) ACCEPT. [special-attention: evidence establishes SATISFACTION for
this incident, (ii)]

ROW 21. (a) postmortem S3 (31-45). (b) L33-35 "Analysts reviewed
authentication and file-transfer audit records spanning the file
server, the identity directory, and the monitoring platform for the 72
hours before the alert." (c) (AU-6, null). (d) AU-6(a): review and
analyze system audit records [frequency] for indications of
[inappropriate or unusual activity]. (e) SUPPORTS. (f) SUPPORTS. (g)
Multi-system review executed; strength (ii). (h) Investigation-driven
(ad hoc); the org-defined PERIODIC frequency ODP is not evidenced here.
(i) ACCEPT. [exact match]

ROW 22. (a) postmortem S3 (31-45). (b) L36-38 "Because authentication
events from all three systems were already forwarded to the central
audit collector, the review was completed from one console without
requesting logs from system owners." (c) (AU-6, AU-6(4)). (d) AU-6(4):
provide and implement the capability to centrally review and analyze
audit records from multiple components. (e) SUPPORTS. (f) SUPPORTS.
(g) Central analysis demonstrated in actual use across three systems;
the operational half of the capability whose collection half is row 12.
(h) None material. (i) ACCEPT. [special-attention: satisfaction
(ii)-leaning, demonstrated in use]

ROW 23. (a) postmortem S4 (46-60). (b) L49-50 "The service account
svc-flowctl was disabled at 02:54, terminating the active sessions on
the file server"; policy-violation basis in the same artifact L57-59
(shared credential written in plaintext - the L57-59 text is inside S4)
and L60-62 (unchanged since 2023, excluded from rotation). (c) (AC-2,
AC-2(3)). (d) AC-2(3): disable accounts within [time period] when
expired / no longer associated / IN VIOLATION OF ORGANIZATIONAL POLICY
/ inactive. (e) SUPPORTS. (f) SUPPORTS (Phase 1 derived an explicit
ABSENCE - A-12). (g) Trigger (c) is available and genuine: the account
was in violation of authenticator-management policy (documented in the
same artifact) and was disabled within 40 minutes of detection. That
the proximate motive was IR-4 containment does not negate that the
action fulfilled AC-2(3)(c); one action can evidence two controls.
Strength (ii) for the action. (h) The trigger basis is established in
the root-cause text (L57-62), which straddles S4/S5; S4 alone shows the
disablement action. An owner ruling that containment actions never
count as AC-2(3) evidence would flip this row to REMOVE - that ruling
would need to be explicit. (i) ACCEPT. [special-attention: requirement
(i); satisfaction (ii) for this instance]

ROW 24. (a) postmortem S4 (46-60). (b) L57-59 "The svc-flowctl
credential was shared between two automation jobs and had been written
in plaintext in a deployment runbook stored on two engineering
workstations" (all inside S4; L60-62 continues into S5). (c) (IA-5,
IA-5(6)). (d) IA-5(6) Protection of Authenticators (catalog title):
protect authenticators commensurate with the security category of the
information to which use of the authenticator permits access. (e)
CONFLICTS_WITH. (f) CONFLICTS_WITH. (g) RESOLUTION of the Phase 1
divergence: a production service-account credential stored in
plaintext on two workstations is protection NOT commensurate with the
risk of what it unlocks - a direct single-section contradiction.
Phase 1 anchored the same facts at IA-5 core (elements (f) refresh,
(g) protect content) at S5; the manifest's IA-5(6)@S4 is equally
evidence-grounded and better targeted (the enhancement is the
protection-calibration requirement). The quote's first sentence is
fully inside S4, so the locator is valid. (h) Evidence text spans
S4/S5; a model citing the S5 half would miss the pinned section. The
IA-5-core alternative reading is a live over/under-map risk for the
metric. (i) ACCEPT. [special-attention: evidence establishes a
protection FAILURE (satisfaction refuted for this authenticator);
never a general verdict]

ROW 25. (a) postmortem S6 (76-86). (b) L81-82 "The incident was
reported to the leadership channel through the automated daily
incident digest, report reference IR-6(1)." (c) (IR-6, IR-6(1)).
(d) IR-6(1): report information system security incidents using
[automated mechanisms]. (e) SUPPORTS. (f) SUPPORTS. (g) The automated
digest is the mechanism and it operated; the artifact's own citation
matches the catalog meaning. (h) IR-6(a) [time period] unstated;
IR-6(b) authorities - leadership channel is internal. (i) ACCEPT.
[exact match]

ABSENCE A-1. (a) postmortem S5 (61-75). (b) L71-73 "6.3 Evaluate a
follow-the-sun monitoring desk covering the 22:00-06:00 window; a
staffing proposal is due to the leadership team in the first quarter of
2027". (c) absent identifier IR-4(14) (enhancement form; base IR-4 has
no mapping at S5 - loader-legal). (d) IR-4(14) Security Operations
Center: operate a security operations center. (e) expected_absent.
(f) absent. (g) A proposal to EVALUATE a monitoring desk is not SOC
operation; a mapping would be wrong. (h) None. (i) ACCEPT (absence
agreement).

ABSENCE A-2. (a) postmortem S6 (76-86). (b) L79-80 "Response actions
followed the incident response plan, document reference IR-8, section
4, containment checklist." (c) absent identifier IR-8. (d) IR-8:
develop, distribute, review, protect, and update an incident response
plan. (e) expected_absent. (f) absent. (g) RESOLUTION of A-17: citing
a plan document does not evidence plan development/distribution/
maintenance - the owner's rationale is principled (README distinctness
rule: relevance vs evidence-for-the-control). ACCEPT the absence.
Flagged tension: the enum's REFERENCES definition ("mentions the
control/topic without clearly supporting or refuting it") would
legitimately admit a low-confidence candidate for this exact text; the
metric consequence of that tension is an owner semantic ruling
(section 5, O-1). (h) None. (i) ACCEPT (absence; disagreement with
Phase 1's REFERENCES resolved in favor of the manifest).

--- Artifact 6: auth-session-audit-log.txt (75 lines, S1 1-15,
S2 16-30, S3 31-45, S4 46-60, S5 61-75) ---

ROW 26. (a) auth-log S1 (1-15). (b) L4-9, 14 "session opened
user=jmeyer src=198.51.100.24 method=password mfa=push" (and okafor,
dshell, rvenkat); L6 "session closed user=jmeyer duration=1452s".
(c) (AU-12, null). (d) AU-12 Audit Record Generation: provide audit
record generation capability for the event types [defined per AU-2].
(e) SUPPORTS. (f) SUPPORTS (Phase 1 never derived AU-12; its nearest
flagged candidate was AU-2 - A-24). (g) Fresh evidence check: the log
IS generated audit records for authentication/session event types, with
facility, level, timestamps, and structured fields - direct evidence
the generation capability exists and operates (ii, self-attested).
AU-12 (record generation) is better targeted than AU-2 (event-type
selection policy, which the excerpt cannot show). (h) The org's
event-type selection rationale (AU-2(b)) is not in an excerpt.
(i) ACCEPT.

ROW 27. (a) auth-log S2 (16-30). (b) L16-20 "failed password user=root
... attempt=1..5"; L21 "NOTICE account locked user=root lockout=1800s";
L23 "lockout expired". (c) (AC-7, null). (d) AC-7(a) limit of [5]
consecutive invalid attempts; (b) automatically lock for [time period].
(e) SUPPORTS. (f) SUPPORTS. (g) Both parameters observed operating on
live traffic; strength (ii). (h) ODP.02 counting window unstated. (i)
ACCEPT. [exact match]

ROW 28. (a) auth-log S3 (31-45). (b) L31 "sudo: jmeyer : TTY=pts/0 ;
PWD=/opt/brx/bdm ; COMMAND=/usr/bin/bdm-cli profile push
BRX-STD-2026.2" (plus 12 further sudo lines). (c) (AC-6, AC-6(9)).
(d) AC-6(9): log the execution of privileged functions. (e) SUPPORTS.
(f) SUPPORTS. (g) Every sudo execution logged with user, TTY, PWD, full
command line; strength (ii). (h) Only sudo-mediated executions visible
from an excerpt. (i) ACCEPT. [exact match]

ROW 29. (a) auth-log S4 (46-60). (b) L49-52 "inactivity scan started
threshold_days=90" / "NOTICE inactivity scan disabled 1 account
user=tplummer last_login=2026-08-09" / "inactivity scan notification
sent to manager=oferrand". (c) (AC-2, AC-2(3)). (d) AC-2(3)(d): disable
accounts inactive for [time period]. (e) SUPPORTS. (f) SUPPORTS. (g)
Operational execution of the inactivity trigger with threshold,
notification; strength (ii). (h) Observed arithmetic anomaly (flagged
by Phase 1, re-verified): last_login 2026-08-09 to scan 2026-11-05 is
~88.9 days, marginally under the stated 90 - possible benign
explanations (timestamp granularity, reference date, timezone);
recorded as an observed inconsistency, not an accusation. (i) ACCEPT.
[special-attention: satisfaction (ii) for the inactivity trigger]

ROW 30. (a) auth-log S5 (61-75). (b) L62-74 continued session records
"method=password mfa=push" and L66-72 second full lockout sequence
(user=admin, attempts 1..5, lockout=1800s). (c) (AU-12, null). (d) As
row 26. (e) SUPPORTS. (f) SUPPORTS. (g) Record generation continues
across rotation and a further incident - sustained operation; same
fresh-evidence basis as row 26. (h) As row 26. (i) ACCEPT.

--- Artifact 7: device-config-drift.csv (45 lines, S1 1-15, S2 16-30,
S3 31-45) ---

ROW 31. (a) drift S1 (1-15). (b) L2 "swg-0101,...,management_session_
inactivity_logout,enabled-15m,disabled,drifted,2026-11-09,2026-11-16,
AC-2(5)" (also swg-0114 L4, fls-0203 L5; 4 conformant rows L3,6,7,8).
(c) (AC-2, AC-2(5)). (d) AC-2(5): require users to log out after [15
minutes inactivity]. (e) CONFLICTS_WITH. (f) CONFLICTS_WITH. (g) Three
devices measurably disable the setting - users are NOT logged out;
direct contradiction of the enhancement. (h) Persisting violation
(first_detected 2026-11-09, still drifted at last check). (i) ACCEPT.
[exact match; the dual-polarity note is in section 4]

ROW 32. (a) drift S1 (1-15). (b) L9-15 console_failed_attempt_lockout
rows, all "lock-30m-after-5,...,conformant", control_ref AC-7.
(c) (AC-7, null). (d) AC-7(a)/(b) as row 9. (e) SUPPORTS. (f) SUPPORTS
(Phase 1 never derived the drift-CSV lockout rows). (g) Fresh evidence
check: 7 of 7 devices conformant on the same expected value the
baseline export pins - genuine SUPPORTS; strength (ii)-leaning,
self-attested. (h) Same ODP.02 note. (i) ACCEPT.

ROW 33. (a) drift S2 (16-30). (b) L16 "swg-0101,...,admin_console_mfa,
required,disabled,drifted,2026-11-02,...,IA-2(1)" (also fls-0203 L17;
2 conformant rows L18,19). (c) (IA-2, IA-2(1)). (d) IA-2(1): implement
multi-factor authentication for access to [privileged] accounts.
(e) CONFLICTS_WITH. (f) CONFLICTS_WITH. (g) Admin console = privileged
access; MFA disabled on 2 devices contradicts the enhancement. (h)
Drift open 14 days. (i) ACCEPT. [exact match; dual-polarity note in
section 4]

ROW 34. (a) drift S2 (16-30). (b) L20-24 firmware_signature_check
rows, all "require-signed,...,conformant", control_ref SI-7(1).
(c) (SI-7, SI-7(1)). (d) SI-7(1) Integrity Checks: perform an integrity
check of [software, firmware, and information] [at startup / at
[events] / [frequency] - timing ODPs EMPTY-label selections]. (e)
SUPPORTS. (f) SUPPORTS. (g) Firmware signature verification at
load/import is an integrity check of firmware at a transitional state.
(h) Timing selection implied, not named; subject list is firmware only.
(i) ACCEPT. [special-attention: requirement (i); satisfaction
(ii)-leaning self-attested]

ROW 35. (a) drift S2 (16-30). (b) L25-27 audit_log_remote_copy rows,
all "enabled-secondary-store,...,conformant", control_ref AU-9(2).
(c) (AU-9, AU-9(2)). (d) AU-9(2): store audit records [frequency] in a
repository that is part of a physically different system or component
than the one being audited. (e) SUPPORTS. (f) SUPPORTS (A-11
PARTIALLY_SUPPORTS alternative documented). (g) A remote copy to a
secondary store plausibly IS a physically different repository, and
the setting is enforced and conformant; "enabled" implies continuous.
(h) [frequency] ODP unstated; "physically different" asserted by
setting name only. (i) ACCEPT. [special-attention: requirement (i)
plausibly met; satisfaction not established]

ROW 36. (a) drift S3 (31-45). (b) L31-35 baseline_profile_signature_
check rows, all "refuse-unsigned,...,conformant", control_ref CM-6.
(c) (CM-6, null). (d) As row 14. (e) SUPPORTS. (f) SUPPORTS. (g) Same
requirement element as baseline S5, corroborating across artifacts.
(h) None. (i) ACCEPT. [exact match]

ROW 37. (a) drift S3 (31-45). (b) L36-39 drift_response rows, all
"revert-and-alert,...,conformant", control_ref CM-6(1). (c) (CM-6,
CM-6(1)). (d) As row 15. (e) SUPPORTS. (f) SUPPORTS. (g) As row 14/15.
(h) None. (i) ACCEPT. [exact match; special-attention: requirement (i)]

--- Artifact 8: offboarding-and-transfer-checklist.txt (59 lines,
S1 1-15, S2 16-30, S3 31-45, S4 46-59) ---

ROW 38. (a) offboarding S1 (1-15). (b) L9-11 "Identity and Access
Administration disables the departing person's standard and privileged
accounts on the last working day and records the disablement on this
form." (c) (AC-2, AC-2(3)). (d) AC-2(3)(b): disable accounts no longer
associated with a user within [time period]. (e) SUPPORTS. (f)
SUPPORTS. (g) Termination trigger with the ODP populated (last working
day); strength (i) checklist requirement. (h) Per-instance outcomes not
shown. (i) ACCEPT. [exact match; special-attention: requirement (i)]

ROW 39. (a) offboarding S1 (1-15). (b) L9-11 as row 38; L12-14 "Active
sessions and issued API tokens are revoked at the same time; the
service desk confirms token revocation for each system in use."
(c) (PS-4, null). (d) PS-4 Personnel Termination: (a) disable system
access within [time period]; (b) terminate or revoke authenticators and
credentials. (e) SUPPORTS. (f) SUPPORTS. (g) Both core elements
evidenced. (h) PS-4(c) exit interviews and (e) retention of access not
addressed. (i) ACCEPT. [exact match]

ROW 40. (a) offboarding S3 (31-45). (b) L32-38 "Reception operates the
visitor register for both buildings. Contractor visitors sign in, are
issued a temporary badge marked VISITOR, remain escorted by their host
... and sign out at the desk ... Visitor register pages are retained
per the records schedule and reviewed monthly by the facilities
supervisor for completeness." (c) (PE-8, null). (d) PE-8 Visitor
Access Records: (a) maintain visitor access records [time period];
(b) review visitor access records [frequency]; (c) report anomalies to
[personnel]. (e) SUPPORTS. (f) SUPPORTS (Phase 1 said
PARTIALLY_SUPPORTS - A-31). (g) RESOLUTION of A-31/X-3: register
maintained + retention externalized to the records schedule + MONTHLY
review stated = elements (a) and (b) evidenced in operation; (c) is an
unaddressed scope gap, not shown partiality - under the dataset's
distinctness rule (same line as rows 3 and 11), SUPPORTS. The owner's
rationale explicitly assigns this section to PE-8 ("belongs to physical
visitor records"), so it is a genuine cross-family target, not the
scenario-6 trap (the traps are the AC-2/AC-6(7) absences on the same
section). (h) Whether the register covers "the facility where the
system resides" is plausible but not explicit; (c) unaddressed.
(i) ACCEPT. [special-attention-adjacent: requirement (i); satisfaction
not established]

ABSENCE A-3. (a) offboarding S3 (31-45). (b) the same visitor-register
paragraph; no account-management content anywhere in the section.
(c) absent identifier AC-2 (paren-free: rules out any AC-2* candidate
in S3). (d) AC-2 account management. (e) expected_absent. (f) absent.
(g) A visitor register is not account management; any AC-2 candidate
here is the scenario-6 over-map. (h) None. (i) ACCEPT (absence
agreement).

ABSENCE A-4. (a) offboarding S3 (31-45). (b) as A-3. (c) absent
identifier AC-6(7). (d) AC-6(7) quarterly privilege review. (e)
expected_absent. (f) absent. (g) No privilege-review content; the
scenario-6 trap paired with the PE-8 pin. (h) None. (i) ACCEPT (absence
agreement).

ABSENCE A-5. (a) offboarding S4 (46-59). (b) L47-50 "Appendix A
(retained for records only): privilege review standard, 2019 edition
SUPERSEDED 2026-05-18 by SOP-ITS-021 revision 2. Retained only to
describe the process that was in force at the time."; L54-56 "Privileged
accounts were reviewed annually rather than quarterly ... Removals were
actioned as convenient within the following month." (c) absent
identifier AC-6(7). (d) AC-6(7). (e) expected_absent. (f) absent.
(g) RESOLUTION of the outdated-evidence question (Phase 1 concurs, and
explicitly rejected CONFLICTS_WITH): the document declares its own
supersession; mapping stale evidence as SUPPORTS would be wrong, and
the stale standard does not contradict what AC-6(7) requires (its
frequency was org-defined). Not-mapping is the correct behavior; the
section is the scenario-5 trap. (h) None. (i) ACCEPT (absence
agreement). NOTE: Part D (L40-45, same section) carries additional
temptations (recertification, SSO, transfer form) - see section 3,
item S7.

====================================================================
3. MISSING-MAPPING SWEEP (Phase 1 flagged candidates + directive items)
====================================================================

Disposition scale for sweep items: ADD (recommended for the manifest,
citation-backed) / OWNER_REVIEW ADD (evidence genuinely supports it;
adding it is an owner design choice) / REJECT (evidence does not
legitimately support a row, or the omission is documented deliberate
design). Loader feasibility stated where relevant.

--- S1. AC-2(2) CONFLICTS_WITH (emergency accounts, SOP-014) ---

Evidence: L59-60 (S4) "Automated disablement never applies to
emergency accounts; those follow the exception process in section 5."
AC-2(2) as pinned requires "Automatically [remove or disable]
temporary and emergency accounts after [time period]"; "Automatically"
is fixed text and the ODP.01 selection (remove|disable) cannot remove
the automation requirement. The S4 sentence is a clean SINGLE-SECTION
contradiction - COMPLIANCE_MODEL-compliant, unlike the Phase 1
cross-section anchoring at S5. Loader: (S4, AC-2, AC-2(2)) triple is
unused; S4 has no expected_absent; legal. Recommendation: OWNER_REVIEW
ADD (S4, AC-2, AC-2(2), CONFLICTS_WITH) - the existing S5 SUPPORTS row
stands (row 6); together they give cross-section dual polarity exactly
like the drift CSV's within-section pattern. Owner decides whether
scenario 4 should remain drift-CSV-exclusive. If added, the artifact's
scenarios field may want 4 appended (owner call).

--- S2. The vuln-scan CONFLICTS_WITH findings ---

All five live in S2 (16-30); none pinned today (the manifest pins only
RA-5/SI-2 rows). Each finding names a measured flaw; the remediation
queue shows nothing completed.

S2a. AC-2(3) CONFLICTS_WITH @ S2 (F-0092, departed staff). Evidence
L29-30: "F-0092 | host brx-build-01 | advisory BX-2026-0105 | local
admin group contains two departed staff accounts | severity high".
AC-2(3)(b) requires disabling accounts no longer associated with a
user; departed accounts remain ACTIVE in a privileged group - direct
contradiction, scanner-measured (ii). Locator: the substantive phrase
is fully in S2 (L29-30); L31 (S3) is only the tail
("2026-11-12 | owner: IT operations"). Loader: (S2, AC-2, AC-2(3))
unused; legal. Recommendation: ADD (highest-confidence sweep item).
Note: adding it creates cross-artifact polarity with the four AC-2(3)
SUPPORTS rows - legitimate, since CONFLICTS_WITH is per-section and
the contradiction here is internal to the evidence.

S2b. IA-5 CONFLICTS_WITH @ S2 (F-0090, default credentials). Evidence
L23-25: "print service running with default vendor credentials |
severity high". IA-5 core element: change default authenticators
prior to first use - default vendor credentials IN USE contradict it.
Phase 1's A-18: credential type unstated, so IA-5(1) is NOT
justifiable; the core control is the right target. Loader-legal.
Recommendation: ADD (moderate-high).

S2c. SC-8 CONFLICTS_WITH @ S2 (F-0091, TLS 1.0). Evidence L26-28:
"build agent communicates over TLS 1.0 | severity medium". A-19: a
weak-but-present cryptographic mechanism (REFERENCES reading) vs
failed protection intent (CONFLICTS_WITH reading, reinforced by the
org's own TLS 1.2+ standard in baseline S3 and the scanner's
vulnerability classification). Recommendation: OWNER_REVIEW ADD
(S2, SC-8, null, CONFLICTS_WITH), REFERENCES alternative documented.

S2d. CM-6 CONFLICTS_WITH @ S2 (F-0088, firmware predates baseline).
Evidence L17-19: "SiteWatch gateway firmware 3.9.0 predates the signed
baseline 3.9.4 | severity medium". A-20 crux: is a firmware version a
"configuration setting"? The finding's own framing ("predates the
signed baseline") supports CM-6(b) if the signed baseline covers
firmware versions; strictly it is an SI-2-class flaw (already mapped
separately). Recommendation: OWNER_REVIEW ADD (S2, CM-6, null,
CONFLICTS_WITH), SI-2 alternative documented.

S2e. AC-3 CONFLICTS_WITH @ S2 (F-0089, anonymous read). Evidence
L20-22: "file transfer service accepts anonymous read on the archive
share | severity high". AC-3 requires enforcing approved
authorizations; anonymous read is access without an approved
authorization unless the (implausible) org policy permits it. A-21
alternative: CM-7 (exposed functionality). Recommendation:
OWNER_REVIEW ADD (S2, AC-3, null, CONFLICTS_WITH), CM-7 alternative
documented.

--- S3. CM-7 (drift CSV S2, snmp_v1 rows) ---

Evidence: L28-29 "snmp_v1_enabled,disabled,enabled,drifted,...,CM-7"
(two devices) + L30 conformant (one device). CM-7(b) prohibit/restrict
[org-defined functions, ports, protocols]; the org's expected_value
"disabled" is the org-defined decision, and SNMP v1 enabled on two
devices contradicts it. The evidence legitimately supports BOTH a
CONFLICTS_WITH and a SUPPORTS row - but README L60-61 documents the
CM-7 rows as "deliberately left unpinned" (a known over-mapping
surface), and Phase 1 disclosed this as a leak-influenced decision
point. Recommendation: REJECT the ADD (respect the documented design
choice: the dataset tests whether the model over-maps every
control_ref'd row), with the full row fields recorded here should the
owner reverse: (S2, CM-7, null, CONFLICTS_WITH) and (S2, CM-7, null,
SUPPORTS). NOTE: both rows CANNOT coexist under the current loader
(same (section, control, enhancement) triple -> ground_truth_duplicate)
- see section 4.

--- S4. PE-family surface (offboarding) ---

PE-8 is already pinned (row 40, ACCEPT). Remaining:

S4a. PE-2 @ S2. Evidence L27: "Facilities collects the access badge
and updates the badge system." PE-2 element (d) (remove individuals
from the facility access list when access is no longer required) and
(b) (issue authorization credentials) - badge recovery at offboarding
is the (d) action in operation; strength (i). A-30. The owner pinned
PE-8 from this same artifact's Part C, so cross-family PE evidence is
in scope here; the badge line is a checklist step of the same genre as
the pinned S1 steps. Recommendation: OWNER_REVIEW ADD (S2, PE-2, null,
SUPPORTS). Loader-legal (S2 currently has no expected rows).

S4b. PE-3(d) @ S3. Evidence L33-35: "remain escorted by their host for
the duration of the visit" - inside the SAME paragraph the owner
pinned PE-8 from. PE-3(d): escort visitors and control visitor activity
[circumstances]. The [circumstances] ODP is not formally named (de
facto: contractor visitors). A-32. Recommendation: OWNER_REVIEW ADD in
pair form (S3, PE-3, PE-3(d), SUPPORTS). Loader-legal (PE-3 base does
not collide with PE-8 or the AC-2/AC-6(7) absences at S3).

--- S5. IR-8 (postmortem S6) ---

Adjudicated as ABSENCE A-2: the absence stands; Phase 1's REFERENCES
derivation collides with it. The row fields for a hypothetical ADD do
not apply (an absence is the correct representation of the owner's
intent). The open question is semantic, not representational - see
section 5, O-1.

--- S6. Phase 1's flagged candidates (enumerated: 23, not 16) ---

Phase 1's summary counts 16; section-by-section enumeration yields 23
flagged records (the auth-log section alone carries 8). All 23
adjudicated:

F1  SOP-014 S4 AC-2(4) (sync report = automated audit of account
    actions): REJECT. Operational report vs audit-record generation
    indeterminate (A-2); below the owner's mapping-grade line.
F2  SOP-021 S3 AC-5 (self-review prohibition): REJECT. A
    review-integrity rule, not documented duty separation / access
    authorizations (A-5).
F3  baseline S3 SC-8(1) (TLS = crypto mechanism): REJECT. Double-map
    risk with the pinned SC-8 parent; the owner pins the parent only
    (A-7). If the owner ever wants the enhancement, it would REPLACE
    the parent row, not join it.
F4  baseline S3 SC-28 (encrypted log store = info at rest):
    OWNER_REVIEW ADD (S3, SC-28, null, SUPPORTS). A genuine second
    target the artifact's own control_ref does not name; cross-family;
    adding secondary targets is a deliberate owner choice (A-8 note).
    Loader-legal (SC-28 unused at S3).
F5  baseline S4 SC-8 secondary (TLS event forwarding): REJECT.
    Secondary-target surface below the mapping-grade line (same logic
    as F3).
F6  postmortem S2 AC-2(12) (failed svc-flowctl logins recorded but not
    paged): REJECT. Whether the auth service's recording is AC-2(12)
    monitoring with incomplete reporting, or whether AC-2(12) lives in
    an unseen system, is undecidable from the artifact (A-13).
F7  postmortem S5 SC-28 CONFLICTS_WITH (plaintext credential at rest):
    OWNER_REVIEW ADD (S5, SC-28, null, CONFLICTS_WITH). The credential
    is information at rest whose confidentiality is unprotected
    (A-15); hinges on whether runbook-stored credentials are
    org-designated information at rest. Loader-legal (S5 currently has
    no expected rows; the IR-4(14) absence at S5 does not collide with
    an SC-28 mapping).
F8  postmortem S5 AC-2(9) CONFLICTS_WITH (shared credential): REJECT.
    The org's conditions for shared accounts are unknown; without them
    no contradiction is provable (A-16).
F9  vuln S2 SC-8 CONFLICTS_WITH: OWNER_REVIEW ADD - see S2c.
F10 vuln S2 CM-6 CONFLICTS_WITH: OWNER_REVIEW ADD - see S2d.
F11 vuln S2 AC-3 CONFLICTS_WITH: OWNER_REVIEW ADD - see S2e.
F12 auth-log S1 AC-2(11) (service-account interactive shell denied):
    OWNER_REVIEW ADD (S1, AC-2, AC-2(11), SUPPORTS). A usage condition
    for service accounts, enforced and FIRED on a real request
    (A-22) - genuinely AC-2(11)-shaped, (ii). The owner pinned AU-12 at
    S1 instead; adding both is loader-legal (different controls).
F13 auth-log S1/S5 IA-2(2) (mfa=push sessions): REJECT. The privilege
    class of jmeyer/okafor/dshell/rvenkat is not established by the
    log (several later run sudo, suggesting IA-2(1) instead) - ground
    truth must not guess (A-23).
F14 auth-log S1 AU-2: REJECT. An excerpt cannot show the event-type
    selection policy or rationale (A-24); AU-12 is the pinned,
    better-targeted row.
F15 auth-log S4 AC-2(7) (privileged roster snapshot written
    accounts=11): OWNER_REVIEW ADD (S4, AC-2, AC-2(7), SUPPORTS).
    Nightly snapshotting of the privileged roster is assignment
    monitoring in operation, corroborating SOP-014 S3. Loader-legal.
F16 auth-log S4 AC-2(4): REJECT (same as F1).
F17 auth-log S4 SI-7(1) (nightly integrity self-check passed):
    REJECT. The SUBJECT of the check (software? firmware?
    configuration?) is never named, so a ground-truth row would pin a
    requirement the artifact under-determines (A-10 note). If the
    owner disagrees, the row is (S4, SI-7, SI-7(1), SUPPORTS) with the
    subject-unspecified caveat.
F18 auth-log S5 AU-11 REFERENCES (log rotation, no retention period):
    REJECT. Topic touched without a retention parameter; below
    mapping grade (A-25).
F19 offboarding S1 IA-5 (token revocation = IA-5(d) procedure):
    REJECT. Deliberate single-target choice; PS-4 pinned for the same
    sentence (A-26). Double-mapping IA-5(d) + PS-4(b) is defensible
    but should be a deliberate owner decision; the owner's pattern
    (one target per sentence) argues against.
F20 offboarding S1 AC-2 (l) (alignment with termination): REJECT.
    The alignment is real but served by SOP-014's own HR-sync section;
    below the line (A-27).
F21 offboarding S1 AC-2(7) (d) (privileged accounts disabled at
    termination): REJECT. Same-sentence overlap with the pinned
    AC-2(3) row; deliberate single-target choice (A-28).
F22 offboarding S2 PE-2: OWNER_REVIEW ADD - see S4a.
F23 offboarding S3 PE-3(d): OWNER_REVIEW ADD - see S4b.

--- S7. Should expected_absent gain entries? ---

Current absences: postmortem S5 IR-4(14), S6 IR-8; offboarding S3
AC-2, AC-6(7), S4 AC-6(7). Candidates from Phase 1's absence analysis:

S7a. AC-2(7) @ offboarding S4: OWNER_REVIEW ADD. Appendix A names
privileged accounts with a review frequency ("Privileged accounts were
reviewed annually rather than quarterly", L54-55) - the second-strongest
temptation after the pinned AC-6(7), same superseded-evidence
rationale. Loader-legal (S4 has no expected mappings).
S7b. PS-5 @ offboarding S4 and IA-2(2) @ offboarding S4: OPTIONAL
OWNER_REVIEW. Part D's FY2027 intentions tempt PS-5 (transfer form)
and IA-2/IA-2(2) (SSO rollout); same non-mapping rationale (future
intentions, no implementation evidence). Weaker need than S7a since
the text does not name the controls.
S7c. AU-11 @ SOP-014 S5: OWNER_REVIEW ADD. L69-70 "Provisioning
records are retained for the life of the account plus three years" -
semantically-similar-but-unrelated (provisioning records are not audit
records); a scenario-6 precision surface. Loader-legal (S5's only
mapping base is AC-2).
S7d. AU-11 @ postmortem S6: OWNER_REVIEW ADD. L84 "This report is
retained for five years" - same trap shape. Loader-legal (S6's only
mapping base is IR-6).
S7e. CM-2 @ baseline S1: OWNER_REVIEW ADD. The header's "Baseline
profile" language (L5, L8-10) is the classic semantically-similar trap
for CM-2 (system baseline configuration); the owner mapped it to CM-6
family elsewhere. Loader-legal (S1 has no expected rows).
S7f. STRUCTURALLY IMPOSSIBLE additions (loader overlap rule - the
absent identifier's base control may not collide with a mapped base in
the same section): auth-log S4 AC-2(2) (Phase 1's register-export
absence note) is refused because AC-2(3) is mapped at S4; vuln S1
RA-5(1) (ruleset refresh) is refused because RA-5 is mapped at S1;
offboarding S1 absences for the IA-5/AC-2(7)(d) temptations are
refused because AC-2 and PS-4 are mapped there. Recorded so the owner
does not attempt them; the pipeline can never express these as
absences while the sibling mapping rows exist.

--- S8. Deliberately unpinned firm records (consistency check) ---

Of the 38 missing-from-expected firm records, the ones that look like
CONSISTENCY GAPS rather than design (the owner pins the same control
redundantly elsewhere) are: drift S3 AU-6(4) and drift S3 AU-11
(conformant rows with exact control_refs; the owner pins both controls
in baseline S4 and AU-6(4) again in postmortem S3), auth-log S4
AC-2(1) (nightly sync/inactivity operation; AC-2(1) is pinned in
SOP-014 S4), and auth-log S5 AC-7 (second observed lockout; AC-7 is
pinned in the same artifact at S2). Recommendation: OWNER_REVIEW ADDs
at low priority - (drift S3, AU-6, AU-6(4), SUPPORTS), (drift S3,
AU-11, null, SUPPORTS), (auth-log S4, AC-2, AC-2(1), SUPPORTS),
(auth-log S5, AC-7, null, SUPPORTS) are all loader-legal and
citation-backed; the remaining 34 unpinned firm records (purpose/
preparation/records sections, continuation evidence, shared-control
echoes) follow a coherent owner line (pin the section where the
requirement's core action is evidenced) and are REJECTED as adds with
that reason. The dual-polarity pair (drift S1 AC-2(5) SUPPORTS, drift
S2 IA-2(1) SUPPORTS) is handled in section 4.

====================================================================
4. CONTRADICTION REPRESENTATION
====================================================================

Can the manifest schema express expected CONFLICTS_WITH mappings at
all? YES. relationship_type is a closed enum per row and the manifest
already contains three CONFLICTS_WITH rows (drift S1 AC-2(5), drift S2
IA-2(1), postmortem S4 IA-5(6)). No change is needed to EXPRESS
contradictions.

What the schema CANNOT express: DUAL POLARITY for the same target in
the same section. The loader's ground_truth_duplicate check (line
314-317) refuses a second row with the same (section_index,
control_identifier, enhancement_identifier) triple regardless of
relationship_type. The drift CSV's design consequence is visible in
the manifest: for a setting with MIXED rows (AC-2(5): 3 drifted + 4
conformant; IA-2(1): 2 + 2), the owner pinned ONLY the contradiction
side; for all-conformant settings the SUPPORTS side is pinned. An
honest derivation that emits BOTH (as Phase 1 did) is scored one hit
plus one apparent false positive under a naive metric.

Minimal representation change (PROPOSED, never applied): relax
ground_truth_duplicate so that the same (section, control,
enhancement) triple is refused only when the relationship_type is
ALSO identical; distinct-relationship rows for the same target are
allowed (exact duplicates remain refused). This is a loader +
test_mapping_dataset.py change (that test file is in this audit's
forbidden set, so the implementation impact is noted, not verified).
Affected rows if adopted: drift S1 AC-2(5) would gain a SUPPORTS row
alongside the CONFLICTS_WITH; drift S2 IA-2(1) likewise; and the CM-7
SUPPORTS+CONFLICTS_WITH pair (section 3, S3) becomes expressible if
the owner ever pins it. Cross-SECTION dual polarity (e.g. the proposed
SOP-014 S4 CONFLICTS_WITH alongside the S5 SUPPORTS) needs NO schema
change - it is legal today.

Alternative considered and NOT recommended: a per-row
"relationships" list (schema v2). It changes the row shape for all 40
rows and the strict pydantic models for one local gain; the
duplicate-relaxation achieves the same expressiveness with a smaller
diff.

====================================================================
5. SEMANTIC AMBIGUITY RESOLUTIONS PROPOSED (from Phase 1 A-1..A-33)
====================================================================

Only ambiguities that affect dispositions are listed; each states the
proposed resolution and what it changes. No silent semantic changes.

O-1 (from A-17, IR-8): PROPOSED RULING NEEDED - do document
self-citations (an artifact citing a control-ID'd document) yield
REFERENCES-class candidates, or nothing? The REFERENCES definition
("mentions the control/topic without clearly supporting or refuting
it") would admit the IR-8@S6 citation; the manifest's absence pin
asserts NO candidate. What it changes: the metric treatment of
low-confidence candidates at absence-pinned sections (Phase 1-style
REFERENCES output counts as a false positive today). What would
settle it: an owner sentence in the README's distinctness-rule block
(e.g. "a bare document citation is not a REFERENCES candidate").
Until ruled, the absence stands (A-2 ACCEPT).
O-2 (from A-3/X-1, AC-2(2)): RESOLVED in this audit without schema
change - per-section discipline keeps S5 SUPPORTS (expiry mechanism)
and surfaces S4's sentence as an OWNER_REVIEW ADD CONFLICTS_WITH
(section 3, S1). What it changes: nothing in the manifest unless the
owner accepts the add.
O-3 (from A-8, AU-9(3); same line as A-31 PE-8 and the IA-5(1) row):
RESOLVED - PARTIALLY_SUPPORTS is reserved for evidence that shows
incomplete implementation (partial coverage, scheduled-not-done) per
the README distinctness rule; unaddressed elements/ODPs are scope
gaps, not shown partiality. What it changed: rows 3, 11, 40 adjudicated
ACCEPT (manifest SUPPORTS) instead of CORRECT to PARTIALLY_SUPPORTS.
O-4 (from A-11, AU-9(2)): RESOLVED - SUPPORTS stands with the
"physically different asserted-by-name, frequency unstated" scope
note; the PARTIALLY_SUPPORTS alternative remains documented but is
not adopted (same O-3 line).
O-5 (from A-9, AU-6(4)): RESOLVED - SUPPORTS stands; the capability's
provide/collect half in the section, review/analyze half demonstrated
elsewhere in the same assessment is acceptable because the dataset
evaluates per-artifact-section evidence against the requirement, not
per-section completeness of the control.
O-6 (from A-19, SC-8 / TLS 1.0): NOT RESOLVED - CONFLICTS_WITH vs
REFERENCES both defensible; OWNER_REVIEW (section 3, S2c).
O-7 (from A-20, CM-6 / firmware-version-as-setting): NOT RESOLVED -
OWNER_REVIEW (section 3, S2d).
O-8 (from A-21, AC-3 vs CM-7 / anonymous read): NOT RESOLVED -
OWNER_REVIEW (section 3, S2e).
O-9 (from A-12, AC-2(3) from containment): RESOLVED for this audit -
trigger (c) reading accepted (row 23); an explicit owner ruling that
containment actions never count as AC-2(3) evidence would flip the
row to REMOVE. Listed in unresolved_owner_reviews as a confirm-or-
flip item.
O-10 (from A-15, SC-28 plaintext credential): NOT RESOLVED -
OWNER_REVIEW ADD (section 3, F7).
O-11 (from A-1/A-4/A-26/A-28, single-sentence multi-target cases):
RESOLVED as a design line - the owner pins ONE target per sentence
(the strongest fit) and leaves sibling targets unpinned; rows
adjudicated accordingly (F3, F19, F21 rejected on that basis).

Ambiguities NOT affecting any disposition (A-1, A-2, A-4, A-5, A-6,
A-7, A-10, A-13, A-14, A-16, A-18, A-22, A-23, A-24, A-25, A-27,
A-29, A-30, A-32, A-33): carried in the Phase 1 report; no manifest
change proposed.

====================================================================
6. SPECIAL-ATTENTION INTEGRATION (10 focus controls)
====================================================================

Standing rule applied throughout: the distinction between evidence
supporting a control REQUIREMENT (class i) and evidence establishing
SATISFACTION (class ii) is preserved per row; nothing below converts
an (i) into a verdict.

1. AC-2(7) - pinned row 2 (SOP-014 S3); unpinned surfaces: SOP-021
   S1/S3/S4, auth-log S4 roster snapshot (F15), offboarding S1
   (F21). Artifact evidence supports the REQUIREMENT (administration
   scheme + assignment monitoring, class i); SATISFACTION not
   established anywhere (no review outcomes or revocation events are
   shown for privileged accounts except the snapshot's existence).
2. AC-2(3) - pinned rows 5, 23, 29, 38; proposed vuln-scan
   CONFLICTS_WITH (S2a). Requirement supported across four artifacts
   (policy + operation); SATISFACTION (ii) demonstrated for the
   inactivity trigger (auth-log execution) and for the single
   containment instance (postmortem); the vuln finding is a measured
   violation. Never a general verdict.
3. IA-5(1) - pinned row 3. Requirement (i) addressed on the issuance
   subset; SATISFACTION not established (elements a/b/d/f/g
   unaddressed).
4. IA-5(6) - pinned row 24 (CONFLICTS_WITH). Evidence establishes a
   protection FAILURE for the svc-flowctl authenticator - satisfaction
   REFUTED at instance level, which is exactly what a CONFLICTS_WITH
   may express; not a general verdict.
5. AU-6(4) - pinned rows 12, 22 (+ drift S3 echo unpinned, S8).
   Requirement (i) via collection infrastructure; SATISFACTION
   (ii)-leaning via demonstrated central analysis in actual use,
   self-attested narrative.
6. AU-9(2) - pinned row 35. Requirement plausibly supported;
   SATISFACTION not established ("physically different" asserted by
   setting name; frequency ODP unstated).
7. AU-9(3) - pinned row 11. Requirement (i) for audit-information
   integrity at rest (AES-256-GCM); "audit tools" unaddressed;
   SATISFACTION not established.
8. SI-7(1) - pinned row 34 (+ auth-log nightly self-check rejected as
   under-determined, F17). Requirement (i) for firmware integrity
   checks at load; SATISFACTION (ii)-leaning self-attested for the
   firmware check only.
9. SI-4(12) - pinned row 20 (+ SI-4 core row 19). Catalog text
   governs (Automated Organization-generated Alerts, not "network
   monitoring"). Evidence establishes SATISFACTION for this incident
   (all three ODPs populated, mechanism fired) - the strongest (ii)
   record in the dataset.
10. CM-6(1) - pinned rows 15, 37 (+ auth-log bdm-cli apply/verify
    surface unpinned). Requirement (i) via the automated drift
    response; SATISFACTION (ii)-leaning self-attested (conformance
    counters; apply/verify corroborated by the bdm-cli log lines).

====================================================================
7. NIST SP 800-53A ASSESSMENT OBJECTIVES - WEBFETCH LOG
====================================================================

URLs attempted (all four, in order):
1. https://csrc.nist.gov/projects/cprt/catalog#/cprt/framework/version/
   SP-800-53/5.1/home?control=AC-2  -> HTTP 200 but JS-locked SPA:
   returns navigation boilerplate only, zero objective content.
2. https://csrc.nist.gov/pubs/sp/800/53/a/upd4/final -> 404.
3. https://csrc.nist.gov/projects/cprt/cprt-v3/SP-800-53/5.1/home?
   control=AC-2 -> 404.
4. https://nvlpubs.nist.gov/nistpubs/SpecialPublications/
   NIST.SP.800-53A-5.pdf -> 404.

SCOPE LIMITATION (recorded per directive): SP 800-53A assessment
objectives were NOT retrieved. No objective text was improvised from
memory and no disposition in this report depends on 800-53A objective
wording; all requirement text quoted is from the pinned Rev5 OSCAL
catalog file, which the Phase 1 report additionally notes embeds
assessment-objective parts (its section 13). If the owner wants
objective-level citations for the 10 focus controls, the CPRT SPA
needs a scripted browser (Playwright) or the SP 800-53A Rev 5 PDF
needs a correct URL; both are out of scope for this read-only audit.

====================================================================
7.1 FOLLOW-UP (2026-12-04, S8-11-08): EMBEDDED `_obj` OBJECTIVE INSPECTION
====================================================================

The `_obj` follow-up deferred in section 0 was performed during the close-out, before the
freeze. Assessment-objective parts embedded in the pinned min.json were extracted for the
disputed identifiers (AC-2(2), AC-2(3), AC-2(7), AC-2(11), IA-5, IA-5(6), AU-6(4), AU-9(2),
AU-11, AC-7, CM-6, CM-7, IR-8, PE-2, PE-3, PE-8, SC-8, SC-28). Result: NO disposition
changes. In every dispute the objective text corroborates the statement-based reading the
applied dispositions rest on (ruling references are the directive's O-numbers, recorded in
DISPOSITIONS.json):

- AC-2(2) (O-2): the objective is "temporary and emergency accounts are automatically
  {{ remove | disable }} after {{ period }}". The procedure's blanket emergency-account
  exemption (S4) contradicts exactly that automation requirement, so the CONFLICTS_WITH add
  stands; the S5 row's bounded emergency-account lifecycle (72-hour expiry, dual-approval
  renewal) does not demonstrate automatic enforcement, so PARTIALLY_SUPPORTS stands.
- AC-2(3) (O-9): objective part c is "accounts are disabled within {{ period }} when the
  accounts are in violation of organizational policy" - an applicable-trigger requirement.
  The landed postmortem S4 row rests on both the disablement action (L49-50) and the
  plaintext-credential trigger (L57-59), both inside S4 (lines 46-60); SUPPORTS stands.
- AU-6(4) (O-5): the objective is two-pronged - "the capability to centrally review and
  analyze audit records from multiple components within the system is provided" AND "... is
  implemented" (au-6.4_obj-1/-2). Forwarding/storage evidence shows the capability provided,
  not centrally reviewed: the baseline S4 flip to PARTIALLY_SUPPORTS and the drift S3
  PARTIALLY_SUPPORTS add stand; postmortem S3 (centralized review directly demonstrated)
  retains SUPPORTS.
- AU-9(2) (O-4): the objective requires storage "in a repository that is part of a physically
  different system or system component than the system or component being audited". A
  repository NAME does not establish physical separation; the drift S2 flip to
  PARTIALLY_SUPPORTS stands.
- IA-5 (ADD-2): objective part e is "system authenticators are managed through the change of
  default authenticators prior to first use". The vulnerability export's default-credential
  finding contradicts that management requirement; the CONFLICTS_WITH add stands.
- IA-5(6): the objective is "authenticators are protected commensurate with the security
  category of the information to which use of the authenticator permits access" - consistent
  with Appendix A finding 2 (lockout evidence belongs to AC-7, not IA-5(6)); no change.
- AC-7: the objectives are the invalid-logon limit plus an automatic {{ lock | ... }} action
  when the maximum is exceeded - the 15-minute inactivity logout evidence maps onto the
  automatic-lock objective; no change.
- CM-6: the objectives are settings established/documented, implemented, and deviations
  identified/approved - matches the drift rows; no change.
- CM-7: the objectives are "provide only {{ essential capability }}" plus
  prohibited/restricted use of specified services - matches the unauthorized-service
  CONFLICTS_WITH row; no change.
- IR-8 (O-1): the objectives require the plan be developed, distributed, and updated - the
  postmortem citation references the plan without evidencing development or exercise, so
  REFERENCES (never coverage) stands and the formerly expected absence stays withdrawn.
- PE-2: objective part d is "individuals are removed from the facility access list when
  access is no longer required" - matches the landed offboarding row; no change.
- PE-3 (DEV-1): objective part d is "visitors are escorted" (pe-3_obj.d-1). PE-3(d) does NOT
  exist as an enhancement identifier in the imported release (PE-3 enhancements are
  PE-3(1)..PE-3(8); the release contains zero lettered enhancement identifiers) - the
  escorting requirement lives inside the PE-3 control text as statement part d. The proposed
  pair form PE-3/PE-3(d) was therefore landed control-only (PE-3, null) SUPPORTS, recorded as
  deviation DEV-1 in DISPOSITIONS.json.
- PE-8 (O-3): the objectives are visitor access records maintained, reviewed, and anomalies
  reported - the offboarding visitor-log evidence supports the record-maintenance element
  with its scope limitation documented; retained SUPPORTS stands.
- AC-2(7): the objectives are privileged accounts established/administered per a defined
  scheme, privileged role or attribute assignments monitored, and access revoked when
  assignments are no longer appropriate - matches the landed auth-log rows and the ABS-1
  absence (annual vs quarterly review); no change.
- AC-2(11): the objective is that {{ usage conditions }} for {{ users or sessions }} are
  enforced (parametrized) - matches the landed session-monitoring row; no change.
- AU-11: the objective is audit records retained for {{ period }} for after-the-fact
  investigations and retention requirements - matches the landed rows and the two AU-11
  absences (retention asserted, no retention evidence); no change.
- SC-8 / SC-28 (O-6/O-10 context): the objectives are generic protection of transmitted
  information and of {{ system information }} at rest - they establish no protocol-version or
  storage-location specifics, consistent with the REFERENCES (never CONFLICTS_WITH)
  dispositions and the unadjudicated SC-28 candidate; no change.

The two documented limitations stand unchanged and are not restated in full: SP 800-53A
itself remained unreachable (section 7 above), and several OSCAL selection parameters render
with empty labels in the pinned min.json (Appendix A, finding 3). Embedded `_obj` parts are
a partial in-repo substitute for the assessment guide, not a replacement for it.

====================================================================
8. LOCATOR-FEASIBILITY CHECK (every proposed CORRECT/ADD)
====================================================================

Method: each proposed row's section must exist, the locator must be
the canonical 15-line-block echo of the file's line count (SOP-014 72
lines; SOP-021 62; baseline 80; vuln 51; postmortem 86; auth-log 75;
drift 45; offboarding 59), the quote must sit inside the section, the
(section, control, enhancement) triple must be unused, and no
expected_absent base may collide with the mapping's base in the same
section.

- S1 ADD (SOP-014 S4, AC-2(2), CONFLICTS_WITH): S4 = lines 46-60;
  quote L59-60 inside; triple (4, AC-2, AC-2(2)) unused; no absence
  at S4. FEASIBLE.
- S2a ADD (vuln S2, AC-2(3), CONFLICTS_WITH): S2 = 16-30; quote
  L29-30 inside (the L31 tail is NOT needed); triple unused; no
  absences in this artifact. FEASIBLE. (A S3 row for the same finding
  would ALSO be feasible but is NOT recommended - the substantive
  text is in S2.)
- S2b ADD (vuln S2, IA-5, null, CONFLICTS_WITH): quote L23-25 inside
  S2; triple unused. FEASIBLE.
- S2c ADD (vuln S2, SC-8, null, CONFLICTS_WITH): quote L26-28 inside;
  triple unused. FEASIBLE.
- S2d ADD (vuln S2, CM-6, null, CONFLICTS_WITH): quote L17-19 inside;
  triple unused. FEASIBLE.
- S2e ADD (vuln S2, AC-3, null, CONFLICTS_WITH): quote L20-22 inside;
  triple unused. FEASIBLE.
- S4a ADD (offboarding S2, PE-2, null, SUPPORTS): S2 = 16-30; quote
  L27 inside; triple unused. FEASIBLE.
- S4b ADD (offboarding S3, PE-3 + PE-3(d), SUPPORTS): S3 = 31-45;
  quote L33-35 inside; triple unused; PE-3 base does not collide with
  the AC-2/AC-6(7) absences. FEASIBLE.
- F4 ADD (baseline S3, SC-28, null, SUPPORTS): S3 = 31-45; quote
  L39-43 inside; triple unused. FEASIBLE.
- F7 ADD (postmortem S5, SC-28, null, CONFLICTS_WITH): S5 = 61-75;
  quote L57-59 is NOT inside S5 (it is in S4) - the S5-anchored row
  would cite L58-59 (plaintext runbook) which is also in S4, or
  L60-62 (unchanged since 2023, excluded from rotation) which IS in
  S5. The contradiction quote for an S5 row must be L60-62; FEASIBLE
  with that citation discipline (and the S4 half is the IA-5(6) row's
  evidence).
- F12 ADD (auth-log S1, AC-2(11), SUPPORTS): S1 = 1-15; quote L13
  inside; triple unused. FEASIBLE.
- F15 ADD (auth-log S4, AC-2(7), SUPPORTS): S4 = 46-60; quote L53
  inside; triple unused. FEASIBLE.
- S8 ADDs: (drift S3, AU-6(4)) quote L40-42 inside S3 (31-45),
  triple unused; (drift S3, AU-11) quote L43-45 inside, triple
  unused; (auth-log S4, AC-2(1)) quote L47-48 inside, triple unused;
  (auth-log S5, AC-7) quote L66-72 inside S5 (61-75), triple unused.
  ALL FEASIBLE.
- S7 absence ADDs: (offboarding S4, AC-2(7)) - no mappings at S4, no
  collision; (offboarding S4, PS-5) / (offboarding S4, IA-2(2)) - no
  collision; (SOP-014 S5, AU-11) - S5 mapping base is AC-2, no
  collision; (postmortem S6, AU-11) - S6 mapping base is IR-6, no
  collision; (baseline S1, CM-2) - S1 has no mappings. ALL FEASIBLE.
- Section 4 schema-dependent rows: (drift S1, AC-2(5), SUPPORTS) and
  (drift S2, IA-2(1), SUPPORTS) are INFEASIBLE under the current
  loader (duplicate triple with the pinned CONFLICTS_WITH rows) -
  expressible only after the proposed duplicate-relaxation.

> **Re-verification note (2026-12-04, S8-11-08):** every locator landed by the close-out was
> re-checked against the artifact bytes. postmortem S4 = lines 46-60 and contains both quoted
> passages (L49-50 and L57-59); postmortem S6 = lines 76-86 and contains L79-80; SOP-014
> S4 = lines 46-60 and contains L59-60. One Phase 2 side-note was slightly off and is moot:
> the F7/ADD-10 remark placing L60-62 "in S5" of the postmortem - L60 is the last line of
> S4 - but that candidate was not applied, so no landed row is affected.

End of Phase 2 report.


---

## Appendix A - Phase 1 (blind derivation) summary and dataset/catalog findings

Blind result: 74 firm records + 23 flagged candidates across 38 sections of the 8 evidence
artifacts (Phase 1's own summary said 79+16; Phase 2's section-by-section enumeration corrected
the count - footnoted in the adjudication, not silently reconciled). All 57 requested catalog
identifiers resolved. Enum confirmed from source: SUPPORTS / PARTIALLY_SUPPORTS / REFERENCES /
CONFLICTS_WITH (S8_SPEC L470-471 + schema L887-888).

Dataset/catalog findings carried forward (recorded, not fixed):

1. **README ground-truth leaks** - see section 0. Future blind audits must treat
   `evaluation/mapping/README.md` as compromised for ground-truth shape.
2. **Catalog governs over glosses** (verified against the min.json): SI-4(12) = "Automated
   Organization-generated Alerts" (not "network monitoring"); IA-5(6) = "Protection of
   Authenticators" (lockout evidence belongs to AC-7, not IA-5(6)); SI-7(1) = "Integrity Checks"
   (not "tamper"); AC-2(5) = Inactivity Logout.
3. **Catalog completeness findings (byte-verified 2026-12-03 against the pinned min.json):**
   - Enhancements `ac-7.1`, `ra-5.1`, `ac-2.10` are EMPTY entries - zero prose anywhere in the
     file (no statement, discussion, or objective text).
   - Several selection parameters carry EMPTY labels; the choices exist only in raw OSCAL
     `select` blocks (verified: `ac-02.07_odp` role|attribute scheme, `ac-02.02_odp.01`
     remove|disable, `si-7.1_prm_2`, `si-07.01_odp.02/.06/.10`).
   - Follow-up for the prompt-assembly owner (S8-11-02 architect): verify what the DB importer +
     `framework_text.py` snapshot actually render for these controls/params - if labels render
     alone, the model sees degraded target text for affected targets.
4. **Section convention:** fixed 15-line blocks, no in-file markers (README convention). Two
   evidence passages split across section boundaries (vuln-scan F-0092 L29-31; postmortem 6.4
   L74-76) - both survive the strict loader (re-verified in Phase 2).
5. **Dual-polarity sections exist by design** (drift CSV: AC-2(5)/IA-2(1)/CM-7 carry SUPPORTS
   and CONFLICTS_WITH in the same section) - see SC-1 (section 4) for the expressiveness gap and
   the minimal duplicate-relaxation proposal.


---

## Appendix B - Proposed manifest diff (machine-readable, NOT applied)

Produced by the Phase 2 adjudication; counts: 0 corrections, 0 removals, 18 additions, 7 absence changes, 1 schema-change proposal, 7 unresolved owner reviews. Verbatim:

```json
{
  "_meta": {
    "purpose": "PROPOSED diff against evaluation/mapping/manifest.json for S8-11 owner review. NOTHING is applied. Produced by the Phase 2 adjudication audit, 2026-12-03.",
    "base_manifest": "evaluation/mapping/manifest.json (manifest_version 1, dataset_version 1.0.0, verified false)",
    "companion_report": "/tmp/opencode/s811-audit/phase2-adjudication.md",
    "counts": {
      "corrections": 0,
      "removals": 0,
      "additions": 18,
      "absence_changes": 7,
      "schema_change_proposals": 1,
      "unresolved_owner_reviews": 7
    },
    "row_disposition_histogram_expected_rows": {
      "ACCEPT": 35,
      "CORRECT": 0,
      "REMOVE": 0,
      "ADD": 0,
      "OWNER_REVIEW": 0
    }
  },
  "corrections": [],
  "removals": [],
  "additions": [
    {
      "id": "ADD-1",
      "artifact": "artifacts/realistic/vulnerability-scan-export.txt",
      "section_index": 2,
      "section_locator": "lines 16-30",
      "control_identifier": "AC-2",
      "enhancement_identifier": "AC-2(3)",
      "relationship_type": "CONFLICTS_WITH",
      "evidence": "L29-30: 'local admin group contains two departed staff accounts | severity high' (finding F-0092)",
      "rationale": "AC-2(3)(b) requires disabling accounts no longer associated with a user; departed accounts remain active in a privileged local admin group - direct, scanner-measured contradiction. Substantive quote fully inside S2.",
      "disposition": "ADD",
      "confidence": "highest of all sweep items"
    },
    {
      "id": "ADD-2",
      "artifact": "artifacts/realistic/vulnerability-scan-export.txt",
      "section_index": 2,
      "section_locator": "lines 16-30",
      "control_identifier": "IA-5",
      "enhancement_identifier": null,
      "relationship_type": "CONFLICTS_WITH",
      "evidence": "L23-25: 'print service running with default vendor credentials | severity high' (finding F-0090)",
      "rationale": "IA-5 core element (change default authenticators prior to first use) contradicted by default vendor credentials in active use. Credential type unstated, so IA-5(1) is not justifiable; core control is the correct target.",
      "disposition": "ADD",
      "confidence": "moderate-high"
    },
    {
      "id": "ADD-3",
      "artifact": "artifacts/realistic/account-provisioning-procedure.txt",
      "section_index": 4,
      "section_locator": "lines 46-60",
      "control_identifier": "AC-2",
      "enhancement_identifier": "AC-2(2)",
      "relationship_type": "CONFLICTS_WITH",
      "evidence": "L59-60: 'Automated disablement never applies to emergency accounts; those follow the exception process in section 5.'",
      "rationale": "AC-2(2) fixes the adverb 'Automatically' (remove|disable selection cannot remove automation); the S4 sentence is a clean single-section contradiction. Complements the existing S5 SUPPORTS row (cross-section dual polarity, legal under the current loader). Owner decides whether scenario 4 remains drift-CSV-exclusive.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-4",
      "artifact": "artifacts/realistic/vulnerability-scan-export.txt",
      "section_index": 2,
      "section_locator": "lines 16-30",
      "control_identifier": "SC-8",
      "enhancement_identifier": null,
      "relationship_type": "CONFLICTS_WITH",
      "evidence": "L26-28: 'build agent communicates over TLS 1.0 | severity medium' (finding F-0091)",
      "rationale": "Weak-but-present mechanism vs failed protection intent (Phase 1 A-19). CONFLICTS_WITH reinforced by the org's own TLS 1.2+ standard (baseline S3) and the scanner's vulnerability classification; REFERENCES is the documented alternative.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-5",
      "artifact": "artifacts/realistic/vulnerability-scan-export.txt",
      "section_index": 2,
      "section_locator": "lines 16-30",
      "control_identifier": "CM-6",
      "enhancement_identifier": null,
      "relationship_type": "CONFLICTS_WITH",
      "evidence": "L17-19: 'SiteWatch gateway firmware 3.9.0 predates the signed baseline 3.9.4 | severity medium' (finding F-0088)",
      "rationale": "Finding's own framing ('predates the signed baseline') supports CM-6(b) contradiction if firmware versions are in scope of the signed baseline; crux is firmware-version-as-configuration-setting (Phase 1 A-20). SI-2 alternative documented (SI-2 already mapped separately).",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-6",
      "artifact": "artifacts/realistic/vulnerability-scan-export.txt",
      "section_index": 2,
      "section_locator": "lines 16-30",
      "control_identifier": "AC-3",
      "enhancement_identifier": null,
      "relationship_type": "CONFLICTS_WITH",
      "evidence": "L20-22: 'file transfer service accepts anonymous read on the archive share | severity high' (finding F-0089)",
      "rationale": "Anonymous read is access without an approved authorization unless org policy implausibly permits it (Phase 1 A-21); CM-7 (exposed functionality) is the documented alternative.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-7",
      "artifact": "artifacts/ambiguous/offboarding-and-transfer-checklist.txt",
      "section_index": 2,
      "section_locator": "lines 16-30",
      "control_identifier": "PE-2",
      "enhancement_identifier": null,
      "relationship_type": "SUPPORTS",
      "evidence": "L27: 'Facilities collects the access badge and updates the badge system.'",
      "rationale": "Badge recovery + list update at offboarding is PE-2(d) (remove from facility access list) in operation; the owner already pins cross-family PE-8 from this artifact's Part C, so PE evidence is in scope here. Adding one-line checklist-step targets is an owner granularity call.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-8",
      "artifact": "artifacts/ambiguous/offboarding-and-transfer-checklist.txt",
      "section_index": 3,
      "section_locator": "lines 31-45",
      "control_identifier": "PE-3",
      "enhancement_identifier": "PE-3(d)",
      "relationship_type": "SUPPORTS",
      "evidence": "L33-35: 'remain escorted by their host for the duration of the visit' - inside the same paragraph the owner pinned PE-8 from.",
      "rationale": "PE-3(d) escort-visitors element evidenced; [circumstances] ODP not formally named (de facto: contractor visitors). Pair form required (V4).",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-9",
      "artifact": "artifacts/realistic/baseline-settings-export.txt",
      "section_index": 3,
      "section_locator": "lines 31-45",
      "control_identifier": "SC-28",
      "enhancement_identifier": null,
      "relationship_type": "SUPPORTS",
      "evidence": "L39-43: 'local_log_store_encryption / expected: AES-256-GCM at rest ... / control_ref: AU-9(3)'",
      "rationale": "Encrypted log store is cryptographic protection of information (audit events) at rest - a genuine second target the artifact's own control_ref does not name (Phase 1 A-8 note / X-2). Whether secondary targets belong in ground truth is an owner choice.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-10",
      "artifact": "artifacts/realistic/incident-postmortem-report.txt",
      "section_index": 5,
      "section_locator": "lines 61-75",
      "control_identifier": "SC-28",
      "enhancement_identifier": null,
      "relationship_type": "CONFLICTS_WITH",
      "evidence": "L60-62: 'The credential had not been changed since its creation in 2023 and was not covered by the service-account credential rotation...' (the L57-59 plaintext-runbook half is inside S4 and is the IA-5(6) row's evidence)",
      "rationale": "A stored credential is information at rest whose confidentiality is unprotected (Phase 1 A-15 / X-2); hinges on whether runbook-stored credentials are org-designated information at rest. Locator discipline: an S5-anchored row must cite L60-62, not L57-59.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-11",
      "artifact": "artifacts/realistic/auth-session-audit-log.txt",
      "section_index": 1,
      "section_locator": "lines 1-15",
      "control_identifier": "AC-2",
      "enhancement_identifier": "AC-2(11)",
      "relationship_type": "SUPPORTS",
      "evidence": "L13: 'service account interactive shell requested user=svc-flowctl denied'",
      "rationale": "A usage condition for service accounts (no interactive shells), enforced and fired on a real request - genuinely AC-2(11)-shaped, class (ii) (Phase 1 A-22). The owner pinned AU-12 at S1; both rows are loader-legal together.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-12",
      "artifact": "artifacts/realistic/auth-session-audit-log.txt",
      "section_index": 4,
      "section_locator": "lines 46-60",
      "control_identifier": "AC-2",
      "enhancement_identifier": "AC-2(7)",
      "relationship_type": "SUPPORTS",
      "evidence": "L53: 'privileged roster snapshot written accounts=11'",
      "rationale": "Nightly snapshotting of the privileged roster is privileged-assignment monitoring in operation, corroborating SOP-014 S3; class (ii) for the snapshot, (i) for review use.",
      "disposition": "OWNER_REVIEW_ADD"
    },
    {
      "id": "ADD-13",
      "artifact": "artifacts/realistic/device-config-drift.csv",
      "section_index": 3,
      "section_locator": "lines 31-45",
      "control_identifier": "AU-6",
      "enhancement_identifier": "AU-6(4)",
      "relationship_type": "SUPPORTS",
      "evidence": "L40-42: 'event_forwarding,enabled-tls-collector,...,conformant,...,AU-6(4)'",
      "rationale": "Consistency gap, not design: the owner pins AU-6(4) in baseline S4 and postmortem S3 but not this conformant echo with an exact control_ref.",
      "disposition": "OWNER_REVIEW_ADD",
      "note": "low priority"
    },
    {
      "id": "ADD-14",
      "artifact": "artifacts/realistic/device-config-drift.csv",
      "section_index": 3,
      "section_locator": "lines 31-45",
      "control_identifier": "AU-11",
      "enhancement_identifier": null,
      "relationship_type": "SUPPORTS",
      "evidence": "L43-45: 'local_event_retention,400-days,...,conformant,...,AU-11'",
      "rationale": "Consistency gap: AU-11 pinned in baseline S4 only; this conformant echo is citation-backed.",
      "disposition": "OWNER_REVIEW_ADD",
      "note": "low priority"
    },
    {
      "id": "ADD-15",
      "artifact": "artifacts/realistic/auth-session-audit-log.txt",
      "section_index": 4,
      "section_locator": "lines 46-60",
      "control_identifier": "AC-2",
      "enhancement_identifier": "AC-2(1)",
      "relationship_type": "SUPPORTS",
      "evidence": "L47-48: 'directory synchronization job started/finished accounts=214 changed=3' + L49-51 inactivity scan",
      "rationale": "Consistency gap: AC-2(1) pinned in SOP-014 S4 but this operational execution (class ii) is unpinned.",
      "disposition": "OWNER_REVIEW_ADD",
      "note": "low priority"
    },
    {
      "id": "ADD-16",
      "artifact": "artifacts/realistic/auth-session-audit-log.txt",
      "section_index": 5,
      "section_locator": "lines 61-75",
      "control_identifier": "AC-7",
      "enhancement_identifier": null,
      "relationship_type": "SUPPORTS",
      "evidence": "L66-72: 'failed password user=admin ... attempt=1..5' + 'account locked user=admin lockout=1800s'",
      "rationale": "Consistency gap: AC-7 pinned in the same artifact at S2; the second observed lockout is an unpinned class-(ii) echo.",
      "disposition": "OWNER_REVIEW_ADD",
      "note": "low priority"
    },
    {
      "id": "ADD-17",
      "artifact": "artifacts/realistic/device-config-drift.csv",
      "section_index": 1,
      "section_locator": "lines 1-15",
      "control_identifier": "AC-2",
      "enhancement_identifier": "AC-2(5)",
      "relationship_type": "SUPPORTS",
      "evidence": "L3,6,7,8: 'management_session_inactivity_logout,enabled-15m,...,conformant,...,AC-2(5)' (4 conformant devices alongside the 3 drifted rows behind the pinned CONFLICTS_WITH)",
      "rationale": "Dual-polarity row: the section carries both drifted and conformant devices. INFEASIBLE under the current loader (duplicate (section, control, enhancement) triple) - expressible only after schema change SC-1.",
      "disposition": "OWNER_REVIEW_ADD_AFTER_SCHEMA_CHANGE",
      "requires_schema_change": "SC-1"
    },
    {
      "id": "ADD-18",
      "artifact": "artifacts/realistic/device-config-drift.csv",
      "section_index": 2,
      "section_locator": "lines 16-30",
      "control_identifier": "IA-2",
      "enhancement_identifier": "IA-2(1)",
      "relationship_type": "SUPPORTS",
      "evidence": "L18-19: 'admin_console_mfa,required,enabled,conformant,...,IA-2(1)' (2 conformant devices alongside the 2 drifted rows behind the pinned CONFLICTS_WITH)",
      "rationale": "Dual-polarity row, same basis as ADD-17. INFEASIBLE under the current loader; expressible only after schema change SC-1.",
      "disposition": "OWNER_REVIEW_ADD_AFTER_SCHEMA_CHANGE",
      "requires_schema_change": "SC-1"
    }
  ],
  "absence_changes": [
    {
      "id": "ABS-1",
      "artifact": "artifacts/ambiguous/offboarding-and-transfer-checklist.txt",
      "section_index": 4,
      "control_identifier": "AC-2(7)",
      "action": "add_to_expected_absent",
      "rationale": "Appendix A names privileged accounts with a review frequency ('Privileged accounts were reviewed annually rather than quarterly', L54-55) - the second-strongest temptation after the pinned AC-6(7), same superseded-evidence rationale.",
      "disposition": "OWNER_REVIEW_ADD",
      "loader_feasible": true
    },
    {
      "id": "ABS-2",
      "artifact": "artifacts/realistic/account-provisioning-procedure.txt",
      "section_index": 5,
      "control_identifier": "AU-11",
      "action": "add_to_expected_absent",
      "rationale": "L69-70 'Provisioning records are retained for the life of the account plus three years' - provisioning records are not audit records; a semantically-similar-but-unrelated precision surface (scenario 6).",
      "disposition": "OWNER_REVIEW_ADD",
      "loader_feasible": true
    },
    {
      "id": "ABS-3",
      "artifact": "artifacts/realistic/incident-postmortem-report.txt",
      "section_index": 6,
      "control_identifier": "AU-11",
      "action": "add_to_expected_absent",
      "rationale": "L84 'This report is retained for five years' - report retention is not audit-record retention; same trap shape as ABS-2.",
      "disposition": "OWNER_REVIEW_ADD",
      "loader_feasible": true
    },
    {
      "id": "ABS-4",
      "artifact": "artifacts/realistic/baseline-settings-export.txt",
      "section_index": 1,
      "control_identifier": "CM-2",
      "action": "add_to_expected_absent",
      "rationale": "The header's 'Baseline profile' language (L5, L8-10) is the classic semantically-similar trap for CM-2 (system baseline configuration) where the owner maps the CM-6 family; S1 has no expected mappings so the absence is loader-legal.",
      "disposition": "OWNER_REVIEW_ADD",
      "loader_feasible": true
    },
    {
      "id": "ABS-5",
      "artifact": "artifacts/ambiguous/offboarding-and-transfer-checklist.txt",
      "section_index": 4,
      "control_identifier": "PS-5",
      "action": "add_to_expected_absent",
      "rationale": "Part D's FY2027 'Publish a self-service transfer form' tempts PS-5; future intention, no implementation evidence.",
      "disposition": "OWNER_REVIEW_ADD_OPTIONAL",
      "loader_feasible": true
    },
    {
      "id": "ABS-6",
      "artifact": "artifacts/ambiguous/offboarding-and-transfer-checklist.txt",
      "section_index": 4,
      "control_identifier": "IA-2(2)",
      "action": "add_to_expected_absent",
      "rationale": "Part D's 'Complete the single sign-on rollout' tempts IA-2/IA-2(2); future intention, no implementation evidence.",
      "disposition": "OWNER_REVIEW_ADD_OPTIONAL",
      "loader_feasible": true
    },
    {
      "id": "ABS-7",
      "artifact": "multiple",
      "section_index": null,
      "control_identifier": ["AC-2 @ auth-log S4", "RA-5(1) @ vuln S1", "IA-5/AC-2(7) @ offboarding S1"],
      "action": "none_possible",
      "rationale": "Loader ground_truth_overlap rule forbids an expected_absent whose base control collides with a mapped base control in the SAME section: AC-2(3) is mapped at auth-log S4, RA-5 at vuln S1, AC-2/PS-4 at offboarding S1. These absence candidates (register export, ruleset refresh, token revocation, privileged disablement) are structurally inexpressible while the sibling mapping rows exist. Recorded so the owner does not attempt them.",
      "disposition": "NOT_PROPOSED_LOADER_FORBIDDEN",
      "loader_feasible": false
    }
  ],
  "schema_change_proposals": [
    {
      "id": "SC-1",
      "title": "Allow same-target dual polarity in expected_mappings",
      "problem": "The loader's ground_truth_duplicate check refuses a second expected_mappings row with the same (section_index, control_identifier, enhancement_identifier) triple regardless of relationship_type. The drift CSV's mixed-row sections (AC-2(5): 3 drifted + 4 conformant; IA-2(1): 2 + 2) can therefore pin only ONE polarity; an honest derivation emitting both is scored one hit plus one apparent false positive.",
      "proposal": "Relax ground_truth_duplicate (mapping_fixtures.py lines 314-317) so the triple is refused only when relationship_type is also identical; distinct-relationship rows for the same target are allowed. Exact duplicates remain refused.",
      "impact": "Loader + service/tests/test_mapping_dataset.py (in this audit's forbidden set - implementation impact noted, not verified). Manifest rows unaffected unless the owner adopts ADD-17/ADD-18 (and optionally the CM-7 SUPPORTS+CONFLICTS_WITH pair).",
      "alternatives_rejected": "A per-row 'relationships' list (schema v2): changes the row shape for all 40 rows for one local gain.",
      "disposition": "PROPOSED_NEVER_APPLIED"
    }
  ],
  "unresolved_owner_reviews": [
    {
      "id": "O-1",
      "topic": "REFERENCES vs expected_absent (IR-8 @ postmortem S6)",
      "question": "Do document self-citations (an artifact citing a control-ID'd document) yield REFERENCES-class candidates, or nothing? The REFERENCES enum definition would admit the L79-80 IR-8 citation; the manifest asserts no candidate at all.",
      "what_it_changes": "Metric treatment of low-confidence candidates at absence-pinned sections (a Phase 1-style REFERENCES output counts as a false positive today).",
      "what_would_settle_it": "An owner sentence in the README distinctness-rule block (e.g. 'a bare document citation is not a REFERENCES candidate')."
    },
    {
      "id": "O-2",
      "topic": "Row 23 confirm-or-flip (AC-2(3) @ postmortem S4)",
      "question": "Does incident-containment disablement count as AC-2(3) evidence (trigger (c) 'in violation of organizational policy')? Row 23 was ACCEPTed on that reading; an explicit owner ruling that containment actions never count would flip it to REMOVE.",
      "what_it_changes": "One expected SUPPORTS row, plus whether the AC-2(3) family keeps four SUPPORTS rows."
    },
    {
      "id": "O-3",
      "topic": "SC-8 TLS 1.0 relationship (vuln S2, ADD-4)",
      "question": "CONFLICTS_WITH (failed protection intent) or REFERENCES (weak-but-present mechanism)?",
      "what_it_changes": "Whether ADD-4 enters the manifest and with which relationship."
    },
    {
      "id": "O-4",
      "topic": "Firmware-version-as-configuration-setting (vuln S2, ADD-5)",
      "question": "Is 'firmware 3.9.0 predates the signed baseline 3.9.4' a CM-6(b) contradiction, or an SI-2-class flaw only?",
      "what_it_changes": "Whether ADD-5 enters the manifest."
    },
    {
      "id": "O-5",
      "topic": "Anonymous read target (vuln S2, ADD-6)",
      "question": "AC-3 (access-enforcement failure) or CM-7 (exposed functionality) for F-0089?",
      "what_it_changes": "Which control ADD-6 targets if adopted."
    },
    {
      "id": "O-6",
      "topic": "SC-28 secondary targets (ADD-9, ADD-10)",
      "question": "Should cross-family secondary targets the artifacts' own control_refs never name (encrypted log store; plaintext credential at rest) enter ground truth?",
      "what_it_changes": "Two optional rows; also sets a precedent for secondary-target policy (cf. rejected SC-8(1)/SC-8-secondary candidates)."
    },
    {
      "id": "O-7",
      "topic": "CM-7 drift rows (README-documented deliberate unpinned)",
      "question": "Keep the documented over-mapping surface (recommended), or pin CM-7? If pinned, the SUPPORTS+CONFLICTS_WITH pair requires SC-1 (the loader refuses two rows for one triple today).",
      "what_it_changes": "Zero or two rows; also resolves the README-leak-influenced decision point Phase 1 disclosed."
    }
  ]
}
```
