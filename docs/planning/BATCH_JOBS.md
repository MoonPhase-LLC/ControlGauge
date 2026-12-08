# ControlGauge — Batch Jobs

Small, independently testable units of work. Position lives in [CURRENT_STATUS](CURRENT_STATUS.md);
scope intent in [MASTER_PLAN](MASTER_PLAN.md); workflow in [EXECUTION_RULES](EXECUTION_RULES.md).
Sprint scope/exit criteria stay in `docs/SPRINTS.md`; this file does not replace them.

**Status values:** `Ready` · `Blocked` · `In progress` · `In review` (PR open) · `Done` (merged,
evidence recorded). **Done criteria for every batch** (in addition to its own): relevant tests
run and recorded, docs updated, `CURRENT_STATUS.md` and this file updated, branch + PR per
`CLAUDE.md`, owner merges.

Evidence line format when closing a batch: `Evidence: <commands run → result>; PR #<n>; commit <sha>`.

## Recovery batches (before Sprint 2)

### R-00 — Continuum planning docs
- **Status:** Done.
- **Deliverables:** `docs/planning/*`, `CLAUDE.md` workflow section, stale-status pointers in
  `README.md`, `docs/SPRINTS.md`, `docs/SPRINT_1_BACKLOG.md`.
- **Acceptance:** documentation-only diff; owner reviews and merges.
- **Evidence:** PR #14 merged as `a63f31f`; CI on `main` success. Docs-only, so no test run required.

### R-01 — S1-08 Sprint 1 exit validation
- **Status:** Blocked on owner (human-gated). Depends: R-00 merged (to record result).
- **Scope:** Owner manually runs the full loop on real Windows (launch → service spawn → health
  check → clean shutdown) in dev mode and confirms the S1-09 packaged result; records sign-off.
  Agent drafts a checklist from `docs/SPRINT_1_BACKLOG.md` S1-08 and `docs/SPRINTS.md` Sprint 1
  exit criteria, and records the owner's go/no-go. Agent does not sign off for the owner.
- **Acceptance:** written owner sign-off (or blocker + mitigation) recorded in
  `docs/SPRINT_1_BACKLOG.md` S1-08 and `CURRENT_STATUS.md`; confirm the occupied-port/impersonation
  fail-closed case is covered by the existing tests (cite test names).
- **Validation:** `uv run pytest` (service), `npm test` (app), `cargo test` (src-tauri) or the
  green CI run on the sign-off commit.

- **Result (2026-11-02):** Owner accepted S1-08 on the documented evidence (PD-009), recorded in
  `SPRINT_1_BACKLOG.md` S1-08. Fail-closed occupied-port/impersonation coverage: pytest
  `test_port_is_os_assigned_and_unaffected_by_an_unrelated_listener`, cargo
  `fake_http_endpoint_with_wrong_response_is_rejected`,
  `child_death_between_liveness_check_and_send_never_leaks_credential_to_replacement_listener`.
  Done with the Sprint 2 PR merge.

### R-04 — Clean-machine retest of the rebranded installer (release task)
- **Status:** Done (owner-reported, 2026-11-03, PD-014). Owner ran the rebranded executable on a
  clean machine: worked well. Recorded in `docs/PACKAGING.md`; edition, install time and installer
  SHA-256 were not provided. Separate from S1-08 (PD-009).

### R-02 — Status/doc reconciliation
- **Status:** Blocked on R-01 (can run in parallel in a docs-only PR if owner prefers).
- **Scope:** Update stale "Sprint 0 draft" status lines in `docs/*.md` that are still accurate as
  design but no longer describe project state; update README status; mark S1-01..S1-09 status in
  `SPRINT_1_BACKLOG.md`. No architectural content changes.
- **Acceptance:** one status story across README, SPRINTS, backlog and CURRENT_STATUS.
- **Validation:** grep for stale statuses; docs-only diff.

### R-03 — Resolve Sprint 2 gating questions with owner
- **Status:** Answered by owner 2026-11-02 (Sprint 2 approved defaults), recorded as PD-006 and in
  `OPEN_QUESTIONS.md` A-2/P-1/P-2; closes when the Sprint 2 PR merges.
- **Scope:** Ask owner for A-2 (DB/model storage location and configurability), and whether
  P-1/P-2 (baseline selection, assessment cloning) are in Sprint 2. Record answers in
  `DECISION_LOG.md` (or ADR in `docs/DECISIONS.md` if architectural) and update `OPEN_QUESTIONS.md`.
- **Acceptance:** A-2 answered or explicitly deferred with a stated interim default approved by owner.

## Sprint 2 — Assessment and Database Layer

Spec: `docs/SPRINTS.md` Sprint 2; schema reference `docs/DATABASE.md`; ADRs D-002, D-005, D-006,
D-016. Any deviation from `DATABASE.md` needs owner approval. New dependencies (SQLAlchemy,
Alembic) require the justification note required by `CLAUDE.md`; they are already named in the
approved stack (D-001).

**Unblocked by owner instruction (2026-11-02, PD-006/PD-007):** R-03's gating answers were given
as approved defaults (A-2 database location; P-1/P-2 deferred; NIST metadata only), and the owner
directed Sprint 2 to proceed while R-01 (S1-08 sign-off) stays pending. One branch,
`claude/sprint-2-assessment-db`, one PR; batches are "Implemented/verified" until it merges.

### S2-01 — SQLAlchemy + Alembic foundation
- **Depends:** R-03 (answered via PD-006). **Status:** Implemented/verified (on branch, PR pending).
- **Dependency note (`CLAUDE.md`):** `sqlalchemy>=2.0.36,<2.1` (locked 2.0.55) and
  `alembic>=1.14,<2` (locked 1.20.1, pulls Mako/MarkupSafe/greenlet) — the ORM and migration tool
  already named in D-001; no lighter option gives versioned, reproducible SQLite migrations.
- **Result:** `storage.py` (per-user data dir, `CONTROLGAUGE_DATA_DIR` dev/test override, PD-008),
  `db/engine.py` (FK pragma + busy timeout on every connection, real transactions, `BEGIN
  IMMEDIATE` for migrations/writes), `db/migrate.py` + `migrations/` (baseline `0001_baseline`),
  `db/bootstrap.py` (fail-closed init, path never logged). Both entry points migrate before
  opening a socket. PyInstaller script ships migrations as data and rebuilds the project wheel.
- **Issues found and fixed:** (1) frozen build missed `db.models`/`db.base` (only imported by
  data-file `env.py`) → imported from `migrate.py`; (2) parallel children migrating one fresh DB
  raced (`SQLITE_BUSY`) → `BEGIN IMMEDIATE`; (3) local packaging reused a stale cached wheel →
  `--reinstall-package`.
- **Evidence (local, Windows, 2026-11-02):** `uv run pytest` → 276 passed; `ruff check`, `ruff
  format --check`, `mypy` (42 files) clean; frozen exe: `pytest tests/test_supervised_process.py
  --service-exe ...` → 11 passed; `cargo fmt --check`, `cargo clippy -D warnings` clean, `cargo
  test` → 91 passed.
- **Deliverables:** SQLite engine/session setup in `service/` at the A-2-approved location;
  Alembic config; empty baseline migration; migration runs on a clean database.
- **Acceptance:** service starts with the DB initialized; migration reproducible on a fresh path;
  DB path never logged with evidence content; nothing bound beyond loopback.
- **Tests:** pytest for engine init and migration-from-scratch; `ruff`, `mypy` clean.
- **Docs:** `service/README.md`, `docs/DATABASE.md` (only if deviating, with owner approval).

### S2-02 — Framework/control schema migration
- **Depends:** S2-01. **Status:** Implemented/verified (on branch, PR pending).
- **Result:** `db/models.py` + migration `0002_framework_assessment` (5 tables; deviations listed
  in `docs/DATABASE.md` §7 for owner approval — constraints only, incl. the composite
  family/framework FK §2 names as the stricter option). `framework_catalog.py` syncs identity
  metadata from `frameworks/*/framework.json` (untrusted: size-limited, strict schema, invalid
  files skipped); `frameworks/nist-800-53-rev5/framework.json` holds name/version/DOI only. No
  control rows inserted. `assessment_control_scope` not created (P-1 deferred).
- **Evidence (local, 2026-11-02):** `alembic upgrade head` + `alembic check` → "No new upgrade
  operations detected" (migration matches models); downgrade/re-upgrade clean; `uv run pytest` →
  296 passed (new `test_schema.py`: FKs, composite FK, uniqueness, checks, UTC round-trip, no
  control content, AST check that no code string literal names NIST); ruff/mypy clean.
- **Deliverables:** models and migration for `framework`, `control_family` (optional per D-016),
  `control`, `control_enhancement`, `assessment` per `DATABASE.md`.
- **Acceptance:** schema matches `DATABASE.md` (deviations listed); no NIST-specific columns or
  hardcoded NIST values; no framework content inserted (Sprint 3).
- **Tests:** pytest for constraints, FK integrity, upgrade from empty DB.

### S2-03 — Assessment CRUD API
- **Depends:** S2-02. **Status:** Implemented/verified (on branch, PR pending).
- **Result:** `GET /frameworks`, `GET/POST /assessments`, `GET /assessments/{id}` behind the
  unchanged D-009 middleware; strict input validation; sanitized error contract
  (`routes/errors.py`) replacing FastAPI's input-echoing 422; documented in `service/README.md`.
  Assessments require an existing framework (P-1/P-2 deferred per PD-006). DB init failure
  reasons added to the private-channel error allowlist.
- **Issues found and fixed:** unknown-field errors echoed the client's key name → reported
  against `body`.
- **Evidence (local, 2026-11-02):** `uv run pytest` → 342 passed (new `test_assessments_api.py`:
  401 on all routes × 3 bad credentials, validation matrix, no input echo, paging, 404s,
  restart persistence, 503 without DB, sanitized 500 + rollback); ruff/mypy clean. Real process:
  `test_assessment_persists_across_a_real_service_restart` and fail-closed data-dir test pass in
  dev and against the frozen exe (`--service-exe` → 13 passed).
- **Deliverables:** authenticated create/list/get endpoints (D-009 token; D-018 identity
  handshake unchanged); input validation; minimal error contract.
- **Acceptance:** endpoints reject missing/invalid credentials; data persists across service
  restarts; assessments require a framework reference (resolved with owner given P-1/P-2).
- **Tests:** pytest for success, validation, unauthorized, persistence across restart.
- **Docs:** `service/README.md` endpoint table.

### S2-04 — Assessment UI (create/list/view)
- **Depends:** S2-03. **Status:** Implemented/verified (on branch, PR pending).
- **Result:** Rust `supervisor/service_api.rs` + 4 Tauri commands over the pinned connection
  (UUID/paging validation in Rust, 32 KiB request / 2 MiB response bounds, closed schemas, only the
  documented bounded error shape relayed). React: Home/Assessments nav (Settings stays a
  placeholder), list (newest first, "Show more" paging, empty/loading/error+retry, service
  not-ready/failed states), create form (local + service field errors on the field,
  `aria-invalid`/`aria-describedby`, focus to first invalid field, duplicate-submit guard,
  framework preselected with an honest "catalog not loaded" note), detail (404 handled; evidence
  marked not available yet). shadcn `input`/`textarea`/`label`/`native-select` added via
  `npx shadcn add` (no new npm dependency).
- **Evidence (local, 2026-11-02):** `cargo fmt --check`, `cargo clippy -D warnings` clean,
  `cargo test` → 103 passed (real-child round trip incl. validation relay and restart
  persistence; fake-endpoint auth header/fixed path, closed schema, oversized response fails
  closed, oversized request never sent); `npm run lint`, `npm run build`, `npm run typecheck:test`
  exit 0; `npm test` → 42 passed (14 new); `npx playwright test` → 2 passed (new create/view/list
  flow in Chromium). Screens reviewed visually from Chromium screenshots.
- **Deliverables:** screens replacing the navigation placeholder; service access through the
  existing Rust-mediated channel (frontend never holds the credential).
- **Acceptance:** user can create/list/view an assessment; accessible (focus, labels) consistent
  with S1-05 conventions; empty/error states.
- **Tests:** Vitest component tests; Playwright smoke path.

### S2-05 — Sprint 2 exit validation
- **Depends:** S2-04. **Status:** Implemented/verified; **owner acceptance pending** (PR review).
- **Exit criteria (`SPRINTS.md` Sprint 2), agent-verified locally on Windows 11, 2026-11-02:**
  - *Create/list/view:* native test `real app: an assessment created in the UI persists across an
    app restart` drives the real debug app (Tauri + Rust supervisor + Python service) through
    create → detail → list; plus Vitest (42) and Playwright browser flow (2).
  - *Persists across app restarts:* same native test closes the app gracefully, relaunches it,
    and finds and opens the assessment; also `cargo test`
    `assessment_survives_a_supervised_child_restart` and pytest
    `test_assessment_persists_across_a_real_service_restart` (dev and frozen exe).
  - *Migration reproducible on a clean DB:* `test_fresh_directory_is_created_and_migrated_to_head`,
    `test_migration_is_idempotent_and_reproducible`, concurrent first start, `alembic check`
    (no drift), downgrade/upgrade round trip.
  - *Packaged service includes new dependencies:* `scripts/package-windows.ps1 -ServiceOnly` +
    `pytest tests/test_supervised_process.py --service-exe ...` → 13 passed (migrations, models,
    framework metadata all load in the frozen exe). Full NSIS installer and clean-machine install
    not rebuilt/re-run this sprint (not requested); CI's packaged-service job covers the frozen exe.
- **Final local evidence (all on `claude/sprint-2-assessment-db`):** service `uv lock --check`,
  `ruff check`, `ruff format --check`, `mypy` (50 files) clean, `pytest` → 344 passed; Rust
  `cargo fmt --check`, `clippy -D warnings` clean, `cargo test` → 103 passed; app `lint`, `build`,
  `typecheck:test` exit 0, Vitest → 42 passed, Playwright → 2 passed, native → 3 passed.
  No test run touched the real `%LOCALAPPDATA%\ControlGauge` (verified absent afterwards).
- **Still required:** owner review/acceptance of the PR, including the `DATABASE.md` §7 schema
  deviations and PD-008. CI on PR #17 (`d2fc79d`, run 41527916889): all 8 checks pass.
- **Acceptance:** `SPRINTS.md` Sprint 2 exit criteria demonstrated: create/list/view, persistence
  across app restart (including packaged build via `scripts/package-windows.ps1` if owner
  requests), migration reproducible on clean DB. Owner acceptance recorded; packaged-build
  PyInstaller spec includes any new service dependencies.
- **Tests:** full CI green; manual restart test recorded with evidence.

## Sprint 3 — NIST 800-53 Framework Engine

Spec: `docs/SPRINTS.md` Sprint 3; source PD-012 (oscal-content v1.5.0); requirements PD-013;
defaults PD-015 (vendored source, baselines as reference data, one-time pinning of unpinned
assessments). Genericity rule: `ARCHITECTURE.md` §8 (no NIST-specific code). One branch,
`claude/sprint-3-framework-engine`, one PR (same pattern as PD-007). Batches are
"Implemented/verified" until the owner merges.

### S3-01 — Vendored OSCAL source and provenance manifest
- **Depends:** PD-012, PD-015. **Status:** Implemented/verified (commit `c53a905`).
- **Result:** upstream catalog + LOW/MODERATE/HIGH/PRIVACY profiles (minified JSON) and the upstream
  license in `frameworks/nist-800-53-rev5/oscal/`, unmodified from tag v1.5.0 (commit `78650f02`);
  `framework.json` pins each file's SHA-256 with release version, tag, commit, URLs, license
  notice, attribution and a no-endorsement statement. `.gitattributes` (`-text`) keeps hashes
  stable across checkouts; README documents the format and how to add a release.
- **Evidence:** `git show HEAD:<file> | sha256sum` matches every pinned hash; files have no line
  breaks to convert.

### S3-02 — Catalog schema (migration 0003)
- **Depends:** S3-01. **Status:** Implemented/verified (commit `cd8082a`).
- **Result:** `catalog_release` + release-scoped family/control/enhancement, `control_part`
  (replaces `official_text`), `control_parameter`, `control_link`, `catalog_resource`,
  `baseline`/`baseline_member`, `assessment.catalog_release_id`; immutability triggers. Deviations
  listed in `DATABASE.md` §8 **for owner review**.
- **Evidence:** `alembic upgrade head` + `alembic check` → no drift; downgrade to 0002 and
  re-upgrade clean; `test_schema.py` (composite FKs, one-owner checks, every trigger, one current
  release, pinned release unchangeable, cross-framework pin refused).

### S3-03 — Generic OSCAL importer
- **Depends:** S3-02. **Status:** Implemented/verified (commit `cd8082a`).
- **Result:** `oscal.py` (hash before parse; size/count/depth/length/token limits; duplicate keys,
  NaN, control characters, dangling parameter references refused; unsupported shapes refused,
  not simplified) and `catalog_import.py` (one-transaction import at startup, verify on later
  starts, `release_conflict` on changed bytes, new releases imported beside old ones, one-time
  pinning). Refused sources are logged with a fixed reason; the service still starts.
- **Evidence:** first import ≈ 1.5 s incl. migrations, re-verify ≈ 0.02 s (supervisor budget
  20 s). `test_oscal.py` (44), `test_catalog_import.py` (21 + 1 symlink test skipped on Windows,
  runs on Linux CI) incl. verbatim round-trip of all 1,196 controls/enhancements and concurrent
  first imports. Shipped catalog: 20 families, 324 controls, 872 enhancements, 12,730 parts,
  1,600 parameters, 5,265 links, 201 references; baselines low 149, moderate 287, high 370,
  privacy 96. AST test: no NIST literals in service code.

### S3-04 — Catalog browsing API
- **Depends:** S3-03. **Status:** Implemented/verified (commit `41f96ab`).
- **Result:** `GET /catalog-releases/{id}`, `/catalog-releases/{id}/controls` (family/baseline
  filters, literal search incl. enhancements, paging ≤ 500), `/controls/{id}` (part trees,
  parameters, enhancements, links resolved to control/enhancement/part/family/resource);
  `/frameworks` reports `current_release`; assessments report and are pinned to it.
- **Evidence:** `test_catalog_api.py` (23): auth on every route, provenance, filters, LIKE
  wildcards literal, no input echo, 404s, every shipped link resolves. Largest control response
  169 KB (bound 2 MiB).

### S3-05 — Rust commands and browsing UI
- **Depends:** S3-04. **Status:** Implemented/verified (commit `6b3bd3b`).
- **Result:** Tauri commands `get_catalog_release`, `list_catalog_controls`, `get_control`
  (closed schemas; UUID-only ids; search bounded and percent-encoded). Framework catalog screen
  (provenance, source/license with all hashes, family/baseline filters, search, paging) and
  control detail (official text in a labeled, attributed region rendered as text nodes; parameter
  placeholders from source labels/choices; parameters, links, enhancements). Assessment screens
  show the pinned release.
- **Evidence:** `cargo test` → 108 passed (round trip fetches every control detail through the
  pinned connection); Vitest → 51 passed (9 new, incl. inert markup); Playwright browser → 2
  passed; native → 4 passed (new: real app browses the shipped catalog). Screens reviewed from
  native screenshots.
- **Known follow-up (not in scope):** part properties are not stored, so the three SP 800-53A
  "Assessment method" parts of a control share one heading (their EXAMINE/INTERVIEW/TEST name is a
  part property). Candidate for a later batch.

### S3-06 — Sprint 3 exit validation
- **Depends:** S3-05. **Status:** Done — PR #18 merged by owner instruction 2026-11-05 (PD-017),
  accepting `DATABASE.md` §8.
- **Exit criteria (`SPRINTS.md` Sprint 3), agent-verified locally on Windows 11, 2026-11-03:**
  - *Full catalog loaded and browsable:* verbatim round-trip test over all 1,196 items; native test
    browses it in the real app; frozen exe imports it from an empty data directory.
  - *No product text presented as official:* official text only inside the labeled "Official
    text" region with the source attribution; product hints outside it; Vitest asserts inert
    rendering.
  - *No NIST-specific hardcoding:* AST test over service code; grep of app/Rust code finds NIST
    only in comments/tests; importer proven on synthetic non-NIST catalogs (ungrouped control,
    unusual ids/part names).
- **Packaging:** `scripts/package-windows.ps1 -ServiceOnly` now bundles each framework directory and
  checks every bundled source against its pinned SHA-256; `pytest tests/test_supervised_process.py
  --service-exe ...` → 13 passed (restart test now imports the catalog from scratch in the frozen
  exe and keeps the pin).
- **Final local evidence (2026-11-03):** service `uv lock --check`, `ruff check`, `ruff format
  --check`, `mypy` (58 files) clean, `pytest` → 460 passed, 1 skipped; Rust `cargo fmt --check`,
  `clippy -D warnings` clean, `cargo test` → 108 passed; app `lint`, `typecheck:test`, `build`
  exit 0, Vitest → 51 passed, Playwright → 2 passed, native → 4 passed. Real
  `%LOCALAPPDATA%\ControlGauge` absent afterwards.
- **Graphify:** `graphify update .` (AST only, local) → 2,099 nodes, 4,965 edges (owner request).
  `graphify label` (LLM) not run, per `CLAUDE.md`.

## Sprint 4 — Evidence Ingestion

Spec: `docs/SPRINTS.md` Sprint 4; gates S-1/S-2 resolved by PD-016; mechanism D-027. One branch,
`claude/sprint-4-evidence-ingestion`, one PR (same pattern as PD-007). Batches are
"Implemented/verified" until the owner merges (merged: PR #19).

### S4-01 — Decisions and limits
- **Depends:** PR #18 merged. **Status:** Implemented/verified.
- **Result:** PD-016 (S-1 mechanism, S-2 limits, pypdf approved), PD-017 (PR #18 merged), D-027
  ADR; `OPEN_QUESTIONS.md` S-1/S-2 resolved; `SECURITY.md` T-01..T-05, T-10, T-11 updated;
  `ARCHITECTURE.md` §3, `USER_FLOWS.md` §5, `PACKAGING.md`, `service/README.md` updated. Limits in
  `evidence/limits.py`.

### S4-02 — Artifact schema and upload API
- **Depends:** S4-01. **Status:** Implemented/verified (commit `97aa67f`).
- **Result:** migration `0004_artifacts` (`DATABASE.md` §9, **owner review**): `artifact`,
  `artifact_section`, identity/section immutability triggers. `POST /assessments/{id}/artifacts`
  (raw body, name in `X-ControlGauge-Filename`), list/detail/sections routes; size, name,
  extension, content-sniff and per-assessment limits checked before storing; duplicates flagged
  (200, `duplicate: true`), never re-parsed; hash-named evidence store.
- **Evidence:** `alembic upgrade head` + `alembic check` (no drift), downgrade to 0003 and
  re-upgrade clean; `test_artifacts_api.py` (43).

### S4-03 — Parsers
- **Depends:** S4-02. **Status:** Implemented/verified (commit `97aa67f`).
- **Result:** `evidence/parsers.py`: PDF (pypdf; per-page sections, encrypted refused, page
  limit), DOCX (zipfile + expat; DTD/entities refused; bounded inflate; heading-path locators;
  tables), TXT (BOM/UTF-8/cp1252; line-range locators), CSV (header + row-range sections;
  row/column limits); chunking ≤ 4,000 chars; every outcome a §3 status with a fixed detail code.
- **Evidence:** `test_evidence_parsers.py` (56) incl. billion-laughs, XXE, a 1,000:1 bomb, lying zip
  directory sizes, entry-count and size limits, corrupt/encrypted PDF.

### S4-04 — Parser containment boundary and harness (D-022)
- **Depends:** S4-03. **Status:** Implemented/verified (commit `97aa67f`).
- **Result:** `evidence/sandbox_windows.py` (D-027): per-parse LPAC AppContainer profile (deleted
  after; stale ones removed at startup), no network capability, `registryRead` + runtime
  capability, input as a read-only stdin handle, explicit handle list, clean environment, per-parse
  scratch; Job Object memory/CPU/one-process/UI limits, kill-on-close; wall-clock and output caps.
  Worker output validated in `evidence/ingest.py`. Non-Windows fails closed.
- **Evidence:** `test_containment.py`: probe denied other evidence, database, data-dir listing,
  profile files, writes outside scratch, live loopback listener, outbound connect, DNS, process
  spawn; no secrets in its environment; stopped at memory/CPU/wall/output bounds; real worker
  parses all four formats contained; 300 MB DOCX bomb refused end to end. With `--service-exe`, the
  frozen `--parse-worker` parses all four formats contained (4 passed).

### S4-05 — Rust commands and evidence UI
- **Depends:** S4-04. **Status:** Implemented/verified (commit `9946ee6`).
- **Result:** Tauri `upload_evidence` (raw IPC body; id and percent-encoded name in IPC headers;
  validated in Rust), `list_artifacts`, `get_artifact`, `list_artifact_sections` (closed schemas).
  Evidence panel on the assessment screen: picker/drop zone, batch/size/type checks, per-file
  results incl. duplicates, per-file status for every outcome with plain-language details, polling
  while processing, extracted text rendered inert with locators. No new capability/permission.
- **Evidence:** `cargo test` → 112 passed (new: upload request validation, closed schema, percent
  decoding, real-service round trip that uploads, flags a duplicate, rejects a mismatch and reads
  the parsed sections); Vitest → 61 passed (10 new); native → 5 passed (new: upload through the
  real app, parsed in the sandbox, duplicate flagged). Screens reviewed from native screenshots.

### S4-06 — Sprint 4 exit validation
- **Depends:** S4-05. **Status:** Done — PR #19 merged by owner instruction 2026-11-05 (PD-018),
  accepting `DATABASE.md` §9 and the PD-016 implementation choices.
- **Exit criteria (`SPRINTS.md` Sprint 4), agent-verified locally on Windows 11, 2026-11-05:**
  - *PDF/DOCX/TXT/CSV upload works:* API tests, Rust round trip, native test.
  - *Malicious/oversized/malformed files rejected safely and contained by the decided boundary:*
    upload rejections (413/415/422/409) store nothing; adversarial parser tests; bomb through the
    real sandbox.
  - *Harness demonstrates containment:* S4-04 evidence (denied/terminated, not assumed).
  - *Duplicates flagged; every outcome maps to a defined `parse_status`:* API tests.
  - *No evidence content in logs:* log-capture test (content and file name absent).
- **Final local evidence (2026-11-05):** service `uv lock --check`, `ruff check`, `ruff format
  --check`, `mypy` (75 files; also `--platform linux`) clean, `pytest` → 575 passed, 6 skipped
  (4 frozen-worker tests need `--service-exe`, 1 non-Windows test, 1 symlink test); frozen exe
  (`package-windows.ps1 -ServiceOnly`) supervised suite + frozen worker → 17 passed; Rust `cargo
  fmt --check`, `clippy -D warnings` clean, `cargo test` → 112 passed (one run in seven had one
  failure that did not reproduce; the test name was not captured, see CURRENT_STATUS); app `lint`,
  `typecheck:test`, `build` exit 0, Vitest → 61 passed, Playwright browser → 2 passed, native → 5
  passed. Real `%LOCALAPPDATA%\ControlGauge` absent afterwards.
- **Known follow-ups (not in scope):** re-parse of an artifact; DOCX headers/footers/footnotes
  are not extracted (body only); OCR (scanned PDFs report `empty`); a parse-progress cancel.

## Sprint 4.5 — Linux parser containment parity

Owner-approved mechanism: bubblewrap (PD-021, D-028). One branch `claude/linux-parser-sandbox`,
one PR. Deployment prerequisite on Linux: bwrap ≥ 0.9.0 and a per-binary AppArmor userns
profile for /usr/bin/bwrap (documented in service/README.md); without it parsing fails closed.

**Merged 2026-11-17 (PD-022):** PR creation blocked by the token (403, PD-020 state) → merged
locally into `main` and pushed under standing owner instruction §7 of the mission prompt.
Evidence: pre-merge re-verification on Linux 2026-11-17 — `uv run pytest -q` → 578 passed,
7 skipped; `ruff check`, `ruff format --check`, `mypy` (77 files) clean. Windows CI verification
rides the `main` push (watched post-merge per §7).

### S4.5-01 — sandbox_linux.py and platform guarding
- **Depends:** owner approval (PD-021). **Status:** Done — merged to `main` 2026-11-17 (PD-022); commit `b67695d`.
- **Result:** `evidence/sandbox_linux.py` (namespaced bwrap sandbox, trusted rlimit bootstrap,
  cached fail-closed capability probe, frozen-Linux refused); `ContainedRunner.available()/run()`
  platform dispatch with the Windows path unchanged.
- **Acceptance:** Linux containment harness green on a bwrap-capable box; Windows pytest still
  575 passed / 6 skipped; ruff + ruff format + mypy clean.

### S4.5-02 — Harness port and Linux-specific tests
- **Depends:** S4.5-01. **Status:** Done — merged to `main` 2026-11-17 (PD-022); commit `9aa5769`.
- **Result:** `test_containment.py` probes dispatch per platform (Windows bodies unchanged);
  `tests/conftest.py` collects `test_containment_linux.py` on Linux only; new fail-closed,
  cache, leftover-state and scratch-bound tests; `containment_probe.py` gains `floodscratch`.
- **Acceptance:** Windows suite count invariant proven; Linux counts recorded.

### S4.5-03 — Docs and deployment prerequisite
- **Depends:** S4.5-02. **Status:** Done — merged to `main` 2026-11-17 (PD-022); commits `58cdf32`, `4d5c9fa`, `bce647f`.
- **Result:** D-028 (+ D-027 amendment note), SECURITY.md T-01/T-11, service/README.md
  (prerequisites + AppArmor profile), DECISION_LOG.md PD-021, CURRENT_STATUS.md.

## Sprint 5 — Local Model Runtime

Spec: `docs/SPRINTS.md` Sprint 5; requirements `docs/MODEL_RUNTIME.md`; decisions D-011, D-017,
D-023; owner model approvals PD-023; mechanism default PD-024 (llama-server subprocess + HTTP).
One branch `claude/sprint-5-model-runtime`, batches committed separately with conventional
messages, reviewer gate before merge (mission §7). Owner requirements (PD-023): model-agnostic
infrastructure, CPU/GPU flexibility, unit/integration test separation (integration skips cleanly
without model files), schema-validation evidence distinguishing sampler enforcement from semantic
quality, embedding tested now but swappable, reproducibility docs (sources/revisions/SHA-256s),
production separation (Sprint 6 curates independently), performance baselines recorded.

### S5-01 — Sprint decisions, dev-model docs, provider configuration contract
- **Depends:** PD-023. **Status:** Done — merged to `main` 2026-11-17 (PD-025); commit `58a2fa1`.
- **Evidence:** `docs/DEV_MODELS.md` (sources, revisions, SHA-256s, auth matrix, baselines);
  `MODEL_RUNTIME.md` §2 mechanism note; `SECURITY.md` T-08/T-23; `model_runtime/config.py` +
  `Settings` env (`CONTROLGAUGE_LLAMA_SERVER`, `CONTROLGAUGE_MODEL_DIR`); httpx promoted to
  runtime dep + `jsonschema` added (justified in PR notes); `tests/test_model_config.py` incl.
  the model-agnostic source guard over service/app/Rust trees. Gates: pytest 588/7sk, ruff,
  mypy linux+win32 clean.
- **Planned:** PD-023/PD-024 recorded; dev-model reproducibility doc (official sources, revisions,
  SHA-256s, download/verification steps, hardware notes, execution instructions; no weights or
  machine-specific paths committed); `MODEL_RUNTIME.md` mechanism note (PD-024); `SECURITY.md`
  updates (model-server credential implementation, T-08 import warning); provider configuration
  contract (data-driven model description: path, id, context, sampling, acceleration — no model
  names hardcoded).
- **Acceptance:** docs merged; a fresh developer can provision both dev models from the doc alone;
  no model identity hardcoded anywhere in `service/` or `app/`.

### S5-02 — ModelProvider interfaces + LlamaCppProvider lifecycle
- **Depends:** S5-01. **Status:** Done — merged to `main` 2026-11-17 (PD-025); commit `ceea877`.
- **Evidence:** protocols (`GenerationCapable`/`EmbeddingCapable`), `LlamaCppProvider`
  (supervised b12480 subprocess, loopback bind, per-launch credential via `LLAMA_API_KEY`
  child env with allowlisted env, capability-specific health checks, stop-then-start switch
  fail-closed, `stop_all` in both entry points); pytest 652/7sk (6 integration live).
- **Planned:** `GenerationCapable`/`EmbeddingCapable` capability protocols; `LlamaCppProvider`
  per PD-024 — supervised subprocess, loopback-only bind on a locally allocated port, per-launch
  credential (D-017: generated by the service, child-scoped env var, never argv/logs/frontend),
  capability-specific health checks (bounded real generation; finite-vector/dimension check),
  start/stop/switch lifecycle per capability with clean in-flight failure; structured error
  taxonomy (fail closed, no cloud fallback).
- **Acceptance:** provider starts/health-checks/stops both dev models offline; unauthorized local
  requests to the model server are rejected; hung/unresponsive child is detected, not trusted.

### S5-03 — Structured generation with schema-constrained sampling
- **Depends:** S5-02. **Status:** Done — merged to `main` 2026-11-17 (PD-025); commit `d62fff1`.
- **Evidence:** json_schema-constrained generation + deterministic validation
  (`model_runtime/validation.py`); schema matrix (nested/required/enum/additionalProperties);
  sampler-enforcement vs semantic-quality evidence recorded (DEV_MODELS.md §5.1: b12480 grammar
  enforces shape, not numeric ranges); offline guard green; pytest 661/7sk ×2.
- **Planned:** JSON-schema-constrained generation (llama-server grammar/`json_schema`); service
  side deterministic schema validation of every result before it is usable; bounded generate
  (timeouts, token budgets); tests over representative schemas — nested objects, required fields,
  enums, invalid-output handling — distinguishing sampler-enforced conformance from the model's
  semantic usefulness; offline verification (no non-loopback traffic).
- **Acceptance:** a structured JSON response round-trips against the real dev model offline;
  invalid output is detected and surfaced, never persisted as trusted data.

### S5-04 — EmbeddingCapable implementation and validation
- **Depends:** S5-02. **Status:** Done — merged to `main` 2026-11-17 (PD-025); commit `d7c0ba8`.
- **Evidence:** real nomic-embed-text-v1.5 embeddings finite, 768-dim (server-observed =
  conftest-pinned), deterministic; `input_too_long` enforced (no silent truncation); D-025
  normalization/metric fields reserved; pytest 666/7sk ×2.
- **Planned:** embeddings via llama-server on the embedding model; finite-value, dimensionality,
  and determinism checks; input chunk limits honored (no silent truncation); normalization/
  similarity-metric fields reserved per D-023/D-025 so Sprint 8 can swap models without
  refactoring; real-model integration tests + model-independent unit tests.
- **Acceptance:** real embeddings from nomic-embed-text-v1.5 are finite, correctly dimensioned,
  deterministic for identical inputs; interface is model-agnostic.

### S5-05 — GGUF import API (untrusted file handling) + persistence
- **Depends:** S5-02. **Status:** Done — merged to `main` 2026-11-17 (PD-025); commit `f163967`.
- **Evidence:** migration `0005_model_files` (+ ORM, apply/rollback, `alembic check`), `gguf.py`
  magic/version/size sniff + streamed SHA-256, `routes/models.py` behind D-009 with fixed detail
  codes, `DATABASE.md` §10; PDEATHSIG launcher-thread fix (spawning-thread death semantics);
  pytest 686/26sk offline, 19/19 integration live (truncated file → 502 `start_failed`, dimension
  learn-and-pin). Review fix round `5934465` added S_ISREG-before-open (N1) and charset parity
  with `evidence/filetype.py` (F2).
- **Planned:** service-side model registration/import: user-provided GGUF path validation
  (extension, GGUF magic sniff, size limits; content treated as untrusted data, never executed);
  model records persisted (migration per `DATABASE.md` §6 if needed); import → provider wiring;
  T-08 provenance warning surfaced to the UI.
- **Acceptance:** an imported GGUF starts via S5-02; malformed/non-GGUF files are refused with
  fixed detail codes; nothing about the import path or file content is logged.

### S5-06 — Rust commands and model management UI
- **Depends:** S5-05. **Status:** Done — merged to `main` 2026-11-17 (PD-025); commit `5959a4c`.
- **Evidence:** 6 Tauri commands (closed `deny_unknown_fields` schemas, canonical-uuid checks,
  dedicated MODEL_START/HEALTH/IMPORT timeouts 900/120/300 s), `tauri-plugin-dialog` with exactly
  `dialog:allow-open`, `ModelManagementScreen` with per-entry T-08 provenance banner; cargo
  fmt/clippy clean; Vitest 69→70, Playwright 3/3; cargo-test Linux failures proven byte-identical
  to `main` via worktree (CI runs cargo test windows-only). Review fix round `5934465` made
  `GET /models` structural (F1: no live checks on the list path; live checks only on
  `POST /models/{id}/health`). Manual UI acceptance run remains operator-gated (open item).
- **Planned:** Tauri commands over the pinned-connection pattern (closed schemas, bounded
  responses); model management screen: import flow, start/stop per capability, health status,
  provenance warning distinct from verified catalog downloads (Sprint 6).
- **Acceptance:** user can import, start, health-check, and stop a model from the UI; accessible
  per S1-05 conventions; empty/error states handled.

### S5-07 — Sprint 5 exit validation
- **Depends:** S5-02..S5-06. **Status:** Done — merged to `main` 2026-11-17 (PD-025); commit `d97cd58`.
- **Evidence:** `test_integration_sprint5_exit_flow_offline` PASS under the offline guard
  (import → start → health → nested-schema generation → embed determinism → stop, via D-009
  routes on a fresh app); performance baselines in `DEV_MODELS.md` §8 (development baselines
  only): 7B generation ~46.5 tok/s server-side warm, 7.9 GiB child RSS; embedding 3.9 ms mean,
  158 MiB RSS. `unshare -rn` hard-offline evidence blocked by AppArmor userns policy (recorded);
  offline guard is the evidence of record.

**Sprint 5 reviewer gate (2026-11-17):** adversarial review from scratch at `d97cd58` → APPROVE
conditional on F1/F2; fix round `5934465` (fresh developer) resolved F1 (structural `GET /models`
via `peek_status` — no I/O under the manager lock, list path never contacts a child) and F2
(charset class imported from `evidence/filetype.py`), plus N1/N2; re-review verdict **APPROVE**
(gates: pytest 725 passed/7 skipped env-live, ruff/format clean, mypy strict clean linux+win32,
cargo fmt/clippy clean, Vitest 70/70, Playwright 3/3; pre-existing Linux cargo-test failures
byte-identical to `main` via worktree, CI runs cargo test windows-only). Final branch head:
`5934465` (9 commits incl. kickoff docs).
- **Planned:** offline end-to-end demonstration per `SPRINTS.md` exit criteria (import → start →
  health-check → structured JSON generation → stop, external network blocked); performance
  baselines recorded (latency, throughput, memory, embedding latency — development baselines only);
  full local gates + reviewer verdict; `CURRENT_STATUS.md`/`BATCH_JOBS.md` finalized.
- **Acceptance:** `SPRINTS.md` Sprint 5 exit criteria demonstrated with evidence; Windows
  invariants intact on CI.

## Sprint 6 — Hardware Detection and Model Recommendations

Spec: `docs/SPRINTS.md` Sprint 6; requirements `docs/MODEL_RUNTIME.md` (§3–§6 rewritten by
S6-01 as the binding Sprint 6 contracts); decisions D-011, D-017, D-023, D-025; owner gate
**PD-026** (two-tier universe, catalog tiers Qwen2.5 1.5B/7B/14B + nomic-embed-v1.5, primary
targets 32 GB VRAM pro + 288 GB aggregate enterprise, universal local model support via curated
catalog + user-managed registry, S-4 secure downloads, hallucination-minimization integration
points). One branch `claude/sprint-6-hardware-catalog`, batches committed separately with
conventional messages, reviewer gate before the §7 merge. Implementation spec: the Sprint 6
architect deliverable (2026-11-22). **Invariants grow-only:** offline baseline 706p/27sk pytest,
cargo 106p/8f Linux (8 pre-existing failures byte-identical to main), Vitest 70/70.

### S6-01 — Sprint 6 docs: two-tier universe, manifest/profile format, download contract, pipeline integration points
- **Status:** implemented 2026-11-22.
- **Scope:** `MODEL_RUNTIME.md` §3/§4/§5/§6 rewritten into the binding Sprint 6 contracts
  (two-tier universe, strict manifest schema with footprint fields + reserved `evaluation`
  field fail-closed to `unevaluated`, recommendation profiles, the exact §5 recommendation math,
  the §6 download contract + Sprint 6 error-code table); §7 registry distinction note.
  `AI_PIPELINE.md` §13 (documented-not-built integration points). `SECURITY.md` T-08 Sprint 6
  mitigation + T-10 download-log note. `DATABASE.md` §11 placeholder (migration 0006 list).
  `BATCH_JOBS.md` this section. No code, no new tests.
- **Acceptance:** gates unchanged-green (706/27); every S6-02..S6-07 design element traceable
  to a doc sentence.

### S6-02 — Hardware detection module + `/hardware` routes + Rust command
- **Status:** implemented 2026-11-23.
- **Scope:** `service/src/controlgauge_service/hardware/` (`models.py`, `detect.py`,
  `detect_windows.py` DXGI+GlobalMemoryStatusEx via ctypes, `detect_linux.py` /proc/meminfo +
  nvidia-smi); cache `<data_dir>/hardware.json`; `GET /hardware` (structural) +
  `POST /hardware/refresh`; Rust `get_hardware`/`refresh_hardware` with `HARDWARE_TIMEOUT` 15 s;
  TS mirrors. Best-effort per field; `gpus: []` = nothing detected (never an error).
- **Evidence (dev box, 2026-11-23):** `GET /hardware` 200 — `os_name` "linux", kernel
  7.0.0-42-generic, 128 logical cores, RAM 1,081,232,535,552 B, **three** GPUs detected via the
  real `nvidia-smi` path (NVIDIA RTX PRO 6000 Blackwell Max-Q, 102,641,958,912 B ≈ 95.6 GiB
  each — the spec expected a no-GPU box, so real multi-GPU enumeration is validated here, and
  the no-GPU case stays covered by the `parse_nvidia_smi`/route fixtures), disk free
  341,069,848,576 B, `detection_complete` true; unauthenticated GET 401; corrupt/wrong-shape
  cache → deleted + re-detected.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND `--platform win32`
  (the win32-only ctypes attributes are reached via `getattr` inside the probes); pytest
  **757p/27sk** (706 baseline + 51 new: vendor table, nvidia-smi CSV parsing, detection_complete
  semantics, probe-failure degradation, disk-ancestor walk, strict cache round-trip/corruption,
  route auth/cache/refresh/503/no-path-leak/closed-schema); cargo fmt/clippy clean, cargo test
  106p/8f (failing set byte-identical to main); `typecheck:test` + lint + Vitest **70/70**.
- **Limitations recorded:** Windows DXGI + GlobalMemoryStatusEx paths are fixture-verified only
  (no Windows box run them yet); Linux probes AMD/Intel as "nothing detected" (unknown, never
  zero); `nvidia-smi` VRAM values are driver-reported totals.
- **Acceptance:** dev-box evidence recorded above (real RAM/CPU/disk; multi-GPU via nvidia-smi);
  mypy strict both platforms; no new dependency (`uv.lock` untouched).

### S6-03 — Curated catalog: in-repo manifest + strict loader + `/model-catalog` list + packaging
- **Status:** implemented 2026-11-23.
- **Scope:** repo-root `models_catalog/` (`catalog.json` — four PD-026 entries:
  Qwen2.5 1.5B/7B/14B Instruct Q4_K_M FAST/BALANCED/ACCURATE + nomic-embed-text-v1.5 Q4_K_M
  with `embedding_dimensions` 768/L2/cosine and `kv_cache_bytes_per_token` 0; `profiles.json` —
  consumer-cpu / workstation-32gb / enterprise-288gb) with REAL revision pins + per-file
  SHA-256s fetched from the HF API at curation time (provenance table + drift policy in
  `docs/MODEL_CATALOG.md`); strict fail-closed loader (`model_catalog/manifest.py`, the
  `framework_catalog.py` pattern: `extra="forbid"`, frozen, 256 KiB cap, any refusal = fixed
  `catalog_unavailable`, download URLs must embed the entry's literal revision and end with the
  declared filename); `GET /model-catalog` structural list — installed state from
  `model_file.sha256_hash` matches (partial shard set reports its rows but is NOT installed;
  S6-05 swaps the lookup to `model_source`, schema identical); `catalog_unavailable` added to
  `MODEL_RUNTIME_ERROR_CODES` (503, mirrors the database_unavailable family);
  `scripts/package-windows.ps1` `--add-data models_catalog` + byte-identical bundle assertions;
  service README "Model catalog" section. Manifest lives OUTSIDE the
  `test_model_agnostic_source_guard` scan trees (guard re-run green).
- **Evidence (2026-11-23):** env-gated live drift detector
  `test_catalog_matches_huggingface.py` **4/4 PASSED** with `CONTROLGAUGE_TEST_ALLOW_DOWNLOAD=1`
  — every declared file's size + SHA-256 matches `api/models/<repo>/revision/<sha>?blobs=true`
  at the pinned revision (1.5B `91cad511…`, 7B `bb5d59e0…`, 14B `b466e1f8…`, nomic
  `0188c9bf…`; raw fetches of 2026-11-22 archived in `/tmp/opencode/s6/`). License recorded per
  card: all four repos declare `apache-2.0` (the 14B GGUF card is Apache, NOT the Qwen research
  license the spec anticipated — recorded what the card says; nomic repo has no LICENSE file,
  so its `license_url` is the model card).
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND `--platform win32`;
  pytest **794p/31sk** (757 baseline + 37 new: content guard incl. DEV_MODELS.md §1
  cross-check on shard-1 + nomic pins, 15+ loader refusal tests against mutated copies of the
  real manifest, root resolution incl. faked `_MEIPASS`, route auth/shape-under-offline-guard/
  totals/installed-state matrix/503 fail-closed). Rust/TS untouched (no cargo/vitest run).
- **Limitations recorded:** all four entries ship `evaluation.status: "unevaluated"`
  (fail-closed until the Sprint 14 suite); `installed` is a SHA-256 proxy until S6-05's
  `model_source` registry; pins are immutable `resolve/<sha>/` URLs — upstream deletion
  fail-closes at download time and the entry must be re-curated (no auto-update, ever).
- **Acceptance:** all four PD-026 entries with real pins served by the structural route;
  env-gated HF match test passes live on this box; manifest loads everywhere (pure JSON
  validation, no network in the default run).

### S6-04 — Secure download + verification (catalog + URL imports) + progress + resume
- **Status:** implemented 2026-11-22.
- **Scope:** `model_runtime/download.py` — `DownloadManager` (exactly one active download,
  daemon worker per start, in-memory records pruned to the 32 most recent terminal ones,
  states pending→downloading→verifying→completed|failed|cancelled, `active()` as the
  structural approval-gate proof, `shutdown()` cancel+join beside `stop_all()` in BOTH entry
  points) and `download_file` (streamed incremental SHA-256 into `<name>.part`; `Range:
  bytes=<n>-` resume that pre-hashes the existing part, 200-to-a-Range restarts from zero with
  the hasher reset; an oversized part is deleted and restarted; exact-size gate then digest
  gate fail-closed BEFORE the `.part`→final rename; cancel checked per chunk and RETAINS the
  part, verification mismatches delete it; disk pre-flight through a `shutil.disk_usage` seam —
  known size gates `size-existing`, unknown size gates `MIN_MODEL_FILE_BYTES`; httpx
  `trust_env=False`, `HTTPTransport(retries=0)`, redirects followed with a cap of 5 and a
  response hook refusing any non-initial `http://` hop — no downgrade; GET only, no user data
  in any request). `model_runtime/registry.py` — `persist_model_import` (+retry variant)
  extracted verbatim from the S5-05 import closure so the import route and download
  registration share one duplicate-aware writer. Routes: `POST /model-catalog/{model_id}/download`
  (THE approval POST; 202 `DownloadStartedOut`; 404 `catalog_entry_unknown`; 409
  `download_active`), `GET /model-catalog/downloads/{id}` (structural poll: state + remote
  filenames + byte counts, never a path), `POST .../cancel` (registered before the param
  route); `POST /models/import-url` (`URLImportRequest`: `expected_sha256` XOR
  `acknowledge_unverified`, else 422 `expected_checksum_required` — PD-026's explicit
  authorization; filename = URL path's last segment, never percent-decoded, fail-closed vs
  traversal/control chars/`DISALLOWED_NAME_CHARS`/255 and must end `.gguf`); local import
  gains enforced `expected_sha256` (422 `expected_checksum_mismatch` with the COMPUTED hash in
  `fields` — structural, T-10-allowed) and the Sprint 5 review fold-in: validation order is
  now shape → existence → extension → display name → sniff (two ordering tests);
  `ImportResult.provenance` widened to `unverified_import|user_checksum` (display channel
  only — no DB column until S6-05). `errors.py`: `DOWNLOAD_ERROR_CODES` (11 fixed messages)
  + `CATALOG_ERROR_CODES` spliced into `MODEL_RUNTIME_ERROR_CODES` as `SPRINT6_ERROR_CODES`;
  `download_cancelled` deliberately a state, not a code. `app.py` gains the `downloads`
  parameter (the `model_runtime` pattern). Rust: `MODEL_CATALOG_TIMEOUT`/`DOWNLOAD_START_TIMEOUT`
  (30 s, asserted ≥ the 10 s default) + `DOWNLOAD_POLL_TIMEOUT` (5 s, asserted ≤ default —
  poll/cancel are in-memory snapshots), closed schemas `DownloadStarted`/`DownloadFileProgress`/
  `DownloadStatus` (`deny_unknown_fields`), commands `start_catalog_download`/
  `get_download_status`/`cancel_download`/`import_model_url` with Rust-side URL-rule/role/
  checksum/PD-026 gating, deadline assertions extended, two argument-validation tests; lib.rs
  registration. NO new capability grants (app-defined commands only). TS: types/commands
  mirrors + serviceIpc mock cases pinning the URL rule and the checksum-or-ack contract.
- **Evidence (2026-11-22):** 58 new offline tests over the S6-03 baseline — 32 loopback
  download-manager tests (fresh, Range resume byte-identical, 200-to-Range restart, oversized
  part, checksum mismatch registers NOTHING and leaves no final file, size mismatch, HTTP 500,
  mid-body connection drop, https-only + loopback-http URL matrix, redirect to http refused,
  redirect-loop cap, disk-space seam, GGUF-sniff refusal before registration, deterministic
  gated cancel mid-stream then resume to completion, duplicate refresh, slot conflict,
  shutdown, multi-file registers the primary only, progress byte counts, record-only URL
  import, and `test_nothing_downloads_without_approval`), 9 models-api additions (ordering
  tests, checksum match/mismatch, import-url contract, disk-space seam), 14 error-code
  tests; pytest **852p/32sk**. Env-gated E2E `test_download_integration.py` **PASSED live**
  with `CONTROLGAUGE_TEST_ALLOW_DOWNLOAD=1` (two runs, ~17 s wall): approval POST → real
  84 MB nomic download from HF → registered row sha256 == the S6-03 manifest pin →
  start/health/stop of the REAL embedding model from the downloaded file → catalog
  `installed=true` → rerun takes the duplicate path. Connect auditor allowed only loopback +
  `*.huggingface.co`/`*.hf.co` by resolved IP.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND `--platform
  win32`; pytest 852p/32sk (source guard green after app/src + Rust changes); cargo fmt/clippy
  `-D warnings` clean; cargo test **108p/8f** — failing set byte-identical to the pre-existing
  known set (child_death ×4, lost_authenticated_connection,
  service_api_round_trip_against_real_python_child, shutdown ×2), +2 new passing Rust tests;
  `typecheck:test` + eslint clean; vitest **70/70**.
- **Limitations recorded:** multi-shard entries register the primary (shard 1) `model_file`
  row only — S6-05's `model_source` carries the full file set; `verification` is in-memory
  until migration 0006 (S6-05); download records are in-memory, so after an app restart an
  orphaned `.part` is picked up by the next attempt of the same file (resume semantics
  documented, records are not); no host allowlist by design (HF CDN redirect targets churn) —
  the integrity control is the fail-closed checksum, the transport control is https-only with
  no-downgrade, and no user data rides any request; `iter_bytes` yields at 1 MiB granularity,
  so cancel lands at chunk boundaries (small loopback fixtures complete inside one chunk —
  the cancel tests use a deterministic mid-stream gate, not timing); one concurrent download
  in V0.1 (no queue).
- **Acceptance:** checksum verification provably fail-closed (mismatch test: no DB row, no
  final file); resume proven on a real Range exchange; nothing downloads at startup (approval
  gate test asserts `DownloadManager.active() is None` on a fresh app); the poll route never
  contacts the runtime and never exposes paths; env-gated nomic E2E (download → verify →
  register → start → health → stop) passes with `CONTROLGAUGE_TEST_ALLOW_DOWNLOAD=1`.

### S6-05 — User-managed registry + external-endpoint backend abstraction + migration 0006 + N5 fix
- **Status:** DONE (2026-11-22).
- **Scope delivered:** migration `0006_model_registry` (model_file `origin`/`verification` via
  deterministic recreate — SQLite cannot ALTER in a CHECK; 1:1 `model_source` with full-file
  `files_json`; loopback-only `external_endpoint` with NO credential column, health-state CHECKs);
  `ExternalEndpointProvider` (real OpenAI-compatible loopback backend: generation + embedding +
  D-023 capability-specific health, shared request plumbing extracted in `provider.py`);
  `/model-endpoints` routes (register with bounded 10 s real probe → 502 refusal on probe
  failure with nothing persisted; structural list; live health; attach via `manager.attach`;
  delete refused 409 while attached); N5 fix (health checks run OUTSIDE the manager lock;
  re-acquire-and-record only if the occupant is unchanged, stale results discarded, caller
  always gets the result); `GET /models` gains `origin`/`verification` (closed-schema extension,
  Rust `ModelFile` + TS mirrors updated); catalog installed-state lookup switched to
  `model_source` with sha-coverage aggregation (one multi-shard registration OR legacy per-shard
  rows both install; partial set lists but is not installed; malformed `files_json` fails
  closed); download registration now writes `model_source` same-transaction (7B shard provenance
  gap closed); duplicate-import merge rules (origin/verification latest-wins, files_json keeps
  the wider coverage, identity fields only overwritten by non-None).
- **Evidence:** migration 0006 upgrade/downgrade/backfill + `alembic check` clean at head;
  18 endpoint-route tests against a stub loopback server (non-loopback/malformed URLs 422
  fail-closed, unreachable 502 with no row, duplicate 409, health outcomes
  ready/unhealthy/unreachable, attach→generate→detach, switch contract, auth);
  N5 re-entrant-stop test runs `status()` on a bounded-join thread (a lock regression fails the
  test instead of hanging the suite); **env-gated integration vs real llama-server b12480:
  21/21 passed in 64.7 s, including `test_integration_external_endpoint_llama_server_round_trip`
  (register→probe→attach→structured generation→health→detach on the standalone 7B; the 10 s
  registration probe held a real generation, whole test 7.26 s warm)**.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND `--platform win32`;
  pytest **885p/33sk** offline (baseline 852p/32sk + 33 new passing + 1 new env-gated skip);
  cargo fmt/clippy `-D warnings` clean; cargo test **108p/8f** — failing set byte-identical to
  the known set; `typecheck:test` + eslint clean; vitest **70/70**.
- **Limitations recorded:** model delete (USER_FLOWS §12) deliberately deferred — the
  `model_source → model_file` FK is ON DELETE RESTRICT, a designed two-step operation for a
  later batch; endpoint credentials are not stored (documented seam, `OPEN_QUESTIONS.md` A-6);
  only OpenAI-compatible backends implemented (`backend` seam documented); registration probe
  budget is a fixed 10 s — a slow first generation on a cold CPU model may refuse registration
  (measured: warm 7B probes in ≪1 s of the budget); `catalog_model_id` is provenance metadata,
  never the installed-state matching key.

### S6-06 — Hardware-aware recommendation engine (combined footprint + multi-GPU sharding awareness)
- **Status:** DONE (2026-11-22).
- **Scope delivered:** `model_catalog/recommend.py` — pure §5 engine (`estimate_footprint`,
  `evaluate_entry`, `evaluate_pair`, `recommend`, `recommend_for_profile`) with exact integer
  forms of the fractions (0.7/0.9/1.5), closed verdict/reason vocabularies, disk gate on known
  data only, unknown-VRAM GPUs excluded (never guessed), per-GPU share AND aggregate checks
  (PD-026 "not one contiguous pool"), sequential_only fallback, curator_withheld no-ceiling gate,
  ×1.5 recommended headroom on the deciding path's budget, >25-pair guard restricting to
  `pairing_default`; `GET /recommendations` + `GET /recommendations/profile/{profile_id}` routes
  (cached hardware only — never a live re-detect; unknown profile 404 `profile_unknown` added to
  `CATALOG_ERROR_CODES` + fixed-message table); Rust mirror structs (`deny_unknown_fields`) +
  `get_recommendations`/`get_profile_recommendations` commands (default `HTTP_REQUEST_TIMEOUT` —
  pure computation) + TS types/commands/serviceIpc mock.
- **Evidence:** 50 new tests (`test_recommend_footprint` 6, `test_recommend_entries` 17,
  `test_recommend_pairs` 14, `test_recommend_routes` 7 + boundary pins) — every normative rule
  has a named failing-then-passing test on synthetic fixtures; shipped catalog × shipped profiles
  pinned EXACTLY (consumer-cpu: 1.5B/7B/nomic recommended, 14B infeasible `insufficient_ram`,
  7B+nomic simultaneous; workstation-32gb: all recommended; enterprise-288gb: full catalog
  recommended — no-ceiling evidence; exact footprint totals pinned per entry so catalog edits
  cannot silently break the owner's targets). **Dev-box live evidence** (real detection: 1 TiB
  RAM, 3× nvidia ≈95.6 GiB VRAM, 317 GiB free — the GPU path decides, NOT the CPU-only shape the
  spec anticipated): all four entries `recommended`, all three pairs `simultaneous`.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND `--platform win32`;
  pytest **936p/33sk** offline; cargo fmt/clippy `-D warnings` clean; cargo test **109p/8f** —
  failing set byte-identical to the known set (+1 new closed-schema test); `typecheck:test` +
  eslint clean; vitest **70/70**; source guard green (the serviceIpc mock uses synthetic catalog
  ids — dev-model substrings stay out of `app/src`).
- **Limitations recorded:** KV/overhead constants are author-assigned estimates (formula +
  provenance in the manifest notes; not measured on real GPUs here); full-offload-only GPU model
  (partial `-ngl` budgets out of scope for recommendations — a user may still start with partial
  offload manually); single-layer granularity unknown without GGUF metadata parsing (the
  per-GPU-share check is the conservative proxy); a GPU with unknown VRAM is excluded from GPU
  budgeting (if that leaves no usable GPU the CPU path decides); a pair whose deciding inputs
  are unknown is OMITTED from reports (the pair vocabulary has no `unknown`; claiming
  `infeasible` from unknown data would be dishonest — rare: RAM is known on every real detection
  and profile); sequential loading is a *verdict* in V0.1 — runtime auto-swap per pipeline phase
  is Sprint 8 work; `installed_model_ids` parameter is reserved for S6-07 UI cross-referencing
  and deliberately does not affect the math; spec's "U-8-style" open question for endpoint
  credentials landed as `OPEN_QUESTIONS.md` A-6 (architecture, not UX).

### S6-07 — UI: tiers, catalog, download approval + progress, registry, endpoints, hardware
- **Status:** DONE (2026-11-22).
- **Scope delivered:** `ModelCatalogScreen` — fixed FAST/BALANCED/ACCURATE tier sections plus an
  "Embedding" section for tier-null entries, per-entry recommendation badge from the S6-06 report
  (`Recommended`/`Feasible`/`Not feasible`/`Needs hardware info`; missing verdict → unknown),
  size/license/short-revision metadata, `Installed` badge, honest `evaluation_suite_pending` note,
  fixed network-capable disclosure (ARCHITECTURE §11: browsing offline, download is the one
  network step), fixed copy pointing CUSTOM-tier/own-source models at the Models screen, 503
  `hardware_unavailable` rendered as a muted note (not an error); `DownloadDialog` — the approval
  gate rendering repository URL + full revision verbatim as INERT text (T-21, never a link) and
  per-file name/size/SHA-256, destination note + fixed network sentence, confirm = the one POST,
  cancel = no request; `DownloadProgress` — 750 ms `setInterval` poll gated to
  pending/downloading/verifying (cleared on terminal + unmount), per-file `formatBytes` byte
  counts, completed status, failed → fixed-code ErrorNotice with retry (re-fires the already
  approved download), transport failure → ErrorNotice with poll restart; `HardwareSummaryCard` —
  closed `/hardware` snapshot + Re-detect, `gpus: []` renders "No GPU detected — CPU-only
  recommendations", unknown scalars render "Not detected", `detection_complete: false` honest
  note; `EndpointSection` — register form (display name, backend select, base URL with the fixed
  loopback helper text, capability checkboxes), client-side loopback enforcement with fixed
  messages BEFORE any request, fixed security note (local addresses only; no credentials stored),
  list with last-health badge (healthy/unreachable/unhealthy/Not checked), Check health,
  per-capability "Use for generation/embedding" (attach), occupant "Stop" via the role stop
  route (endpoint registry id = role model_id), Remove (409 `endpoint_attached` while in use);
  `UrlImportSection` — URL + role + optional 64-hex checksum + required "This source is not
  verified" acknowledgment to submit without one (disabled button mirrors the service contract),
  fixed provenance disclosure, reuses `DownloadProgress`; `ModelManagementScreen` — header "My
  models", origin badge (`Catalog download`/`Local import`/`URL import`) + verification badge
  (`Unverified`/`Checksum verified`/`Catalog verified`) per entry, PROVENANCE_WARNING updated
  (no "coming in a later release"; contrasts with catalog-verified downloads) and skipped for
  `catalog_download` entries, mounts the three new sections, empty state mentions the catalog;
  `App.tsx` — nav entry `model-catalog` "Model catalog" (distinct id: `catalog` is taken by the
  framework catalog), View union + section/viewFor/switch; Rust side (this batch):
  `get_model_catalog` command + `CatalogFile`/`CatalogEntry`/`ModelCatalog` structs, five
  endpoint commands with deadlines asserted ≥ the 10 s default (`ENDPOINT_REGISTER_TIMEOUT` 30 s,
  health/attach 20 s, list/delete default; D-026), `Endpoint`/`EndpointList`/`AttachResult`
  mirrors, uuid-shape guard on path interpolation, closed-schema tests; service: `CatalogEntryOut`
  gains `files` (closed-schema extension; ENTRY_FIELDS pin updated); TS types/commands mirrors +
  serviceIpc mock for every new command.
- **Evidence:** vitest **85/85** (15 new: `modelCatalog.test.tsx` 7 — tiers from fixture,
  verdict-badge mapping incl. unknown, 503 degrade-to-note, approval dialog shows URL/revision/
  SHA and does NOT call `start_catalog_download` until confirm (cancel = zero requests), poll
  starts/stops on terminal state with fake timers, failed → fixed-code ErrorNotice + working
  retry, not-ready gate; `endpoints.test.tsx` 7 — loopback block client-side (non-loopback AND
  https refused before any request), malformed/blank address refusals, register with declared
  capabilities, attach with the right role + occupant Stop via role stop, health badge states +
  Check health update, 409 `endpoint_attached` Remove refusal; `models.test.tsx` +1 origin/
  verification badge test incl. no-warning-on-catalog-download); Playwright **4/4** (new
  `catalog-screen.spec`: tiers visible, approval interaction, cancel sends nothing, confirm fires
  exactly one `start_catalog_download`; models smoke updated to "My models" + import-card
  scoping); two latent mock bugs found and fixed by the new tests (download args used
  `download_id` instead of the camelCase wire key; `start_catalog_download` ignored the entry's
  real filenames; mock `stop_model` now mirrors the S6-05 endpoint-detach extension).
- **Gates:** cargo fmt --check + clippy `-D warnings` clean; cargo test **112p/8f** — failing set
  exactly the known one; `typecheck:test` + eslint clean; vitest **85/85**; `npm run build` exit
  0; Playwright **4/4**; service pytest **936p/33sk** offline (source guard green — fixtures use
  synthetic ids `catalog-gen-*`/`catalog-embed-*` only).
- **Limitations recorded:** manual UI acceptance run (import→download→start→health→stop from the
  built app) is operator-gated and recorded as the sprint's open item; download progress is
  per-file byte counts — no speed/ETA in V0.1; Windows detection displays fixture-verified code
  until the owner's machine run; endpoint attach while another model occupies the role performs
  the documented stop-then-attach switch (UI shows only the occupant's Stop after the switch);
  tier sections are fixed frontend labels — a catalog with a new tier value would need a UI
  release (closed vocabulary, fail-visible); approval dialog shows the repository URL as inert
  text, not a link (no network egress from a click).

### S6-08 — Sprint 6 exit validation
- **Status:** DONE (2026-11-23).
- **Scope delivered:** env-gated `service/tests/test_integration_sprint6_exit_flow.py`
  (3 tests over ONE fresh app, the whole module under the `offline_guard`; skips cleanly
  when the dev environment is unset): cold `GET /hardware` (real detection) →
  `GET /recommendations` (detected hardware) → the three profile routes with the honest
  no-ceiling assertions (enterprise-288gb recommends the FULL catalog; workstation-32gb all
  feasible-or-recommended; consumer-cpu never auto-promotes the 14B entry while the 1.5B is
  recommended) → the catalog embedding entry registered with the manifest pin ENFORCED
  (`expected_sha256`, so a passing run proves the dev file byte-identical to the catalog
  download) → start → real embed health (768-dim, finite) → stop → external endpoint
  register(probe)/attach/generate/health/stop against a loopback stub. The download step is
  EXCLUDED from the guarded section (the real-network E2E stays in
  `test_download_integration.py`). Fix-forward: the S6-07 commit left a shadowed duplicate
  `CatalogFileOut` in `routes/model_catalog.py` (ruff F811 + mypy `no-redef` at HEAD) —
  removed the undocumented first definition, zero behavior change. Planning docs finalized
  (this section, CURRENT_STATUS, DEV_MODELS §6/§9, MODEL_RUNTIME §4).
- **Evidence (dev box, 2026-11-23):** `GET /hardware` — os_name "linux", kernel
  7.0.0-42-generic, cpu_model "x86_64" (`platform.processor()`), 128 logical cores, RAM
  1,081,232,535,552 B, **three GPUs via the real `nvidia-smi` path** (NVIDIA RTX PRO 6000
  Blackwell Max-Q Workstation Edition, 102,641,958,912 B ≈ 95.6 GiB each — the GPUs are
  occupied by another workload but ARE detectable; occupancy ≠ absence), model-dir free
  340,225,961,984 B, `detection_complete` true. Detected-hardware recommendations exercise
  the REAL GPU path (aggregate 3×0.9×95.6 GiB AND per-GPU share both clear every entry):
  all four entries `recommended`, all three pairs `simultaneous` (14B total 12,209,335,968 B
  vs per-GPU budget ≈ 92.4 GiB). Profiles: workstation-32gb and enterprise-288gb full catalog
  `recommended`/`simultaneous` (the no-ceiling property); consumer-cpu 1.5B/7B/nomic
  `recommended`, 14B `infeasible` (`insufficient_ram`) — honest tiering. Footprint estimates
  identical across all four hardware sources. Exit-flow module **3/3 PASSED** (1.81 s);
  env-gated download E2E **1/1 PASSED** (16.92 s): real 84,106,624 B nomic fetch from pinned
  revision `0188c9bf…`, streamed SHA-256 == manifest pin `d4e38889…95ac`, `model_file` +
  `model_source` rows `origin=catalog_download`/`verification=catalog_manifest`, start →
  real embed health (768-dim) → stop, rerun takes the duplicate path.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND
  `--platform win32` (136 files each); pytest **936 passed / 36 skipped** offline (the
  S6-07 passed baseline of 936 stands unchanged; the new module's 3 tests are all env-gated
  skips offline — skipped 33 → 36). Rust/TS untouched by this batch — the
  S6-07 baselines stand (cargo **112p/8f** with the documented failing set; vitest **85/85**;
  Playwright **4/4**).
- **Limitations recorded:** the multi-GPU RECOMMENDATION path on real hardware is exercised
  only on this box's three EQUAL GPUs — the uneven-bank straggler case (aggregate passes,
  one GPU's share fails) remains synthetic-fixture-only; Windows detection (DXGI +
  GlobalMemoryStatusEx) is fixture-verified until the owner's Windows machine run —
  SPRINTS.md exit criterion 1's Windows half is owner-gated, the Linux half is demonstrated
  here; `nvidia-smi` VRAM values are driver-reported totals, not free-at-runtime; the
  operator-gated manual UI acceptance run (import→download→start→health→stop from the built
  app) remains the sprint's standing open item.
- **Acceptance:** SPRINTS.md Sprint 6 exit criteria demonstrated with recorded evidence —
  detection on real hardware (Linux half here, Windows half owner-gated as noted); accurate
  feasible/recommended tiers including the honest no-ceiling property on the owner's 288 GB
  target; a real model downloaded + verified end to end (checksum fail-closed, registered,
  started, health-checked, stopped). Windows invariants re-verified on CI after the §7 merge
  (post-merge task; CI runs only on main pushes).

## Sprint 6.1 — Cross-Platform Validation and Development Infrastructure Hardening

Owner-issued scope (2026-11-25): permanently address the workflow deficiencies that let
platform-specific test failures reach main (fix-forward 3 and 4) — pre-merge CI validation,
merge protection, platform-independent regression tests, a unified local validate command, a
CI fallback ladder, and governance updates. NOT Sprint 7; classification (AI-2) stays open.
One branch `claude/sprint-6-1-validation-hardening`, batches committed separately, reviewer +
security-reviewer gate before the §7 merge. Implementation spec: the Sprint 6.1 architect
deliverable (2026-11-25, persisted `/tmp/opencode/sprint61-spec.md`).
**Investigation root cause (§1):** `ci.yml` has carried `pull_request: [main]` triggers since
S1-07 — the workflow was never the problem. PR creation 403s under the origin PAT's
fine-grained permission categories (PD-020; Administration + Pull-requests:write missing,
verified live 2026-11-25), so §7 merges bypass the PR path and only `push: [main]` CI fires;
platform bugs surfaced post-merge as fix-forwards. Permission limitation the governance
adapted around, not an intentional skip-validation decision. Repo is PUBLIC → hosted runners
unmetered (no Actions-quota concern).

### S6.1-01 — Sprint 6.1 kickoff docs
- **Status:** implemented 2026-11-25.
- **Scope:** this section; `CURRENT_STATUS.md` position + update log; `MASTER_PLAN.md` Sprint
  6.1 row (plus correcting the stale Sprint 5/6 rows to their merged states). Docs-only diff.
- **Result:** kickoff docs committed; branch `claude/sprint-6-1-validation-hardening` pushed.
- **Validation:** docs-only (R-00 precedent); commit SHA recorded in the batch entry.
- **Push note:** kickoff commit `b161c83` pushed 2026-11-25 (docs-only — allowed). The
  branch then grew S6.1-02..06 commits LOCALLY; pushing is blocked at the ci.yml commit by
  the origin PAT's missing **Workflows** fine-grained category (owner informed; grant list:
  Workflows RW — unblocks the push; Administration RW — branch protection §3; Pull
  requests RW — un-breaks PD-020 PR creation; Actions RW — dispatch/rerun). Until granted,
  no branch CI runs exist; batch results above are LOCAL offline evidence.

### S6.1-02 — CI workflow hardening: branch-push triggers, workflow_dispatch, CI Gate
- **Status:** implemented 2026-11-25 (commit `eb625ea`); push BLOCKED — see S6.1-01 note.
- **Scope:** `.github/workflows/ci.yml` only — `push` triggers += `'claude/**'`; add
  `workflow_dispatch`; concurrency group becomes per-branch
  (`ci-<head-ref||branch>`, cancel-in-progress for non-main); append a `ci-gate` aggregator
  job (`needs:` all five jobs, `if: always()`, fails unless every mandatory job == success —
  skipped ≠ passed) as the ONE stable required-check name for branch protection. Header
  comment updated. claude.yml / claude-code-review.yml untouched; all job contents, caching,
  permissions, timeouts unchanged (7 check-runs → 8, purely additive).
- **Validation:** YAML parses locally (advisory); authoritative validation = push the sprint
  branch → first branch-triggered CI run, 5 jobs + CI Gate green on ubuntu + windows legs;
  record run ID. If red from a workflow bug, fix on the branch (main still runs the old
  workflow until the §7 merge — main is never the canary). RISK R-6: pushing workflow-file
  changes may 403 (fine-grained PAT "Workflows" category) — if so, surface to owner (Q-4).
- **Depends:** S6.1-01. Sequencing-critical: observed green on the branch before later
  batches are trusted.
- **Result (local):** ci.yml changed verbatim per spec §1(a)+(b) — `push` += `claude/**`,
  `workflow_dispatch` added, per-branch concurrency group, `ci-gate` aggregator appended
  (needs all five jobs, `if: always()`, fails unless every `*=success`); all job contents,
  caching, permissions, timeouts untouched. YAML validated locally. **PUSH BLOCKED
  (R-6 confirmed live):** the origin PAT (regenerated by the owner 2026-11-25 ~22:48, admin
  role) still lacks the fine-grained **Workflows** category — git push rejects with
  "refusing to allow a Personal Access Token to create or update workflow … without
  `workflow` scope". Branch CI observation pending the category grant; everything else
  proceeded locally.

### S6.1-03 — Dispatch seams + cross-platform parameterized tests (ff4 + ff3 classes)
- **Status:** implemented 2026-11-25 (commits `1b7f548` + `8d750bd`).
- **Scope:** minimal production seams, default behavior preserved exactly:
  `hardware/detect.py` `_platform_probes(platform_key=None)` + `detect_hardware(..., *,
  platform_key=None)` (never shadows `import platform`); `model_runtime/args.py`
  `build_child_env(credential, *, environ=None)` (pure dict logic). One-line companion fix:
  `test_hardware_models.py` `_platform_probes` lambda gains `platform_key=None`. New
  `service/tests/test_hardware_dispatch.py` (7 tests, parametrized BOTH backends from any
  host: wrong-backend invocation proof via counters, partial failure, total failure, unknown
  values, unsupported keys, default==host, os_version stays host-derived; NO global
  `sys.platform` monkeypatching). `test_model_args.py` += 4 tests (synthetic Windows environ
  keys arrive, full-allowlist-copy equality, absent-when-unset, default still reads
  process env).
- **Validation:** targeted pytest green on both CI OSes; full offline suite **936 + N
  passed** (record exact N); ruff + `ruff format --check` clean; mypy strict clean linux AND
  `--platform win32`.
- **Depends:** S6.1-01 (parallel with S6.1-02 allowed; both on the branch before S6.1-07).
- **Result:** seams landed exactly per spec — `detect.py` `platform_key` (dispatch +
  docstring), `args.py` `environ` (Mapping-injection), `test_hardware_models.py` lambda
  gained `platform_key=None`; new `test_hardware_dispatch.py` = **17 test cases** (both
  backends from any host, counter-proven wrong-backend invocation, partial/total failure,
  unknown values, unsupported keys, default==host, host-derived os_version; NO global
  sys.platform monkeypatching); `test_model_args.py` += 4 seam tests. Gates: pytest
  **957 passed / 36 skipped** offline (= 936 + 21), ruff + format clean, mypy strict clean
  linux AND `--platform win32` (137 files). Windows-leg proof rides the branch CI run
  (pending push).

### S6.1-04 — Test-suite OS-assumption audit + fixes (§4)
- **Status:** implemented 2026-11-25 (commit `4c94afd`).
- **Scope:** grep-driven sweep (platform dispatch, paths/separators, env, case sensitivity,
  exec discovery, subprocess/signals, shell, temp/newlines/truncate, hardware probes,
  appdata, symlinks/locking/net; Rust patterns incl. `MAIN_SEPARATOR`, `taskkill`) + manual
  shortlist review; classification table (file → category 1 contract / 2 simulated /
  3 native → finding → action) recorded in this entry; fixes pin invariants (never
  skip-to-green; `collect_ignore_glob` stays the only gating mechanism). Rust: verify the
  documented cargo 8f set still matches; never "fix" it. A found PRODUCTION platform bug
  stops and surfaces — not fixed silently under this sprint.
- **Validation:** full offline pytest with before/after per-platform collection counts;
  ruff/format/mypy×2 clean; Windows CI leg's collected count verified (D-028 invariant: no
  linux-only test collects on Windows).
- **Depends:** S6.1-03.
- **Result:** 12-category grep sweep + shortlist review across service (56 test files),
  Rust (supervisor modules), app TS (sweep-level). Classification: the suite already has
  the sanctioned shape (contract tests; seams from S6.1-03; `collect_ignore_glob` native
  gates; POSIX-only APIs gated with documented reasons). **One latent host-assumption
  FIXED** (`4c94afd`, test-only): `test_build_child_env_survives_empty_environment`'s
  POSIX branch asserted an exact key-set while stripping only POSIX-named keys — silently
  dependent on the host not exporting `SystemRoot`/`ComSpec`/`PATHEXT` (wine/cross-toolchain
  hosts can); strip now iterates `_ENV_ALLOWLIST` single-source, Windows keys kept only
  under `win32` (assertion strengthened in determinism, nothing weakened, no skip added).
  Rust: the documented cargo 8f verified count+class, names recorded (all
  `supervisor::tests`; taskkill/tasklist Windows-only class + one pre-bwrap parse
  expectation) — fed to S6.1-05's baseline. Counts unchanged: **957 passed / 36 skipped**;
  ruff/format/mypy×2 clean. No production bug found. D-028 live proof = branch CI's
  windows collected count (pending push).

### S6.1-05 — Unified local validate command + cargo baseline + docs/CI.md
- **Status:** implemented 2026-11-25 (commit `84bb449`).
- **Scope:** new `scripts/validate` (bash, fast + `--full`, exit 0/1/2, preflight, honest
  labeling: `[linux native]` vs `[win32 SIMULATED]` banners and the standing line that
  simulated win32 is NOT native Windows execution — native Windows = CI run IDs only);
  new `scripts/cargo-test-baseline.txt` (the 8 documented failing cargo test names,
  machine-readable with provenance comments; baseline-compare in the script: new failure →
  exit 1, baseline-stale → loud warning + exit 0, exact match → green); new `docs/CI.md`
  (job/check-run table, CI Gate as the required check, triggers + concurrency +
  duplicate-run rationale, validate usage, cargo baseline mechanism, Windows-validation
  honesty rules, the §7 fallback ladder: hosted → authorized self-hosted (ephemeral, no
  secrets, fork-PR caveat) → owner-authorized VM → local-simulation-preliminary-only;
  gate stays BLOCKED if native Windows validation is unavailable — report, never fake);
  README dev-section one-liner.
- **Validation:** `scripts/validate` exit 0 (fast); `scripts/validate --full` exit 0 with
  the cargo baseline exactly satisfied; outputs recorded.
- **Depends:** S6.1-04.
- **Result:** all landed per spec. Baseline captured MECHANICALLY (cargo run at `4c94afd`,
  spec's awk on the `failures:` block, one-for-one diff vs the deliverable list before
  writing). `scripts/validate` fast **EXIT 0** (957p/36sk + seam 30p + mypy×2 137 files +
  vitest 85/85) and `--full` **EXIT 0** (adds build, Playwright 4/4, cargo fmt/clippy
  clean, baseline-compare exact-match). All four baseline-compare paths negative-tested
  via the `CONTROLGAUGE_CARGO_BASELINE` test hook (new-failure → rc1+diff; stale-baseline →
  warn+rc0; exact → rc0; unreadable → rc2). Cargo rc≠0 with NO `failures:` block is always
  a failure (compile-error guard). One additive deviation: the seam pytest selection runs
  as its own labeled `[win32 SIMULATED]` section. README dev-section pointer added
  (stale CI sentence in the same paragraph corrected to match docs/CI.md).

### S6.1-06 — Governance doc integration (§8)
- **Status:** implemented 2026-11-25 (commit `4a291f7`).
- **Scope:** integrate the 12 owner-required rules into EXISTING docs (no new policy doc):
  `CLAUDE.md` Git Workflow (validate before PR; local success ≠ cross-platform proof),
  Forbidden Actions (no weakening tests/CI, no merging on red/pending/cancelled checks, no
  protection bypass), Testing (contracts are platform-independent; platform claims need
  platform-scoped tests); `docs/AGENT_INSTRUCTIONS.md` §7 + §9; `EXECUTION_RULES.md`
  repository rules (main is a validated release line; fix-forward is exceptional; CI changes
  get independent review) + evidence bullets (cite SHA + execution environment;
  pending/cancelled ≠ success; post-validation changes need revalidation; post-protection
  §7 loop = branch → PR → CI Gate green → owner-authorized PR merge).
- **Validation:** docs-only diff; grep check that each rule is present at its insertion
  point; cross-references resolve.
- **Depends:** S6.1-05.
- **Result:** 12/12 rules grep-verified at their insertion points; docs-only commit
  (3 files, +36/−5). CLAUDE.md: validate-step in Git Workflow (renumbered), 3
  Forbidden-Actions bullets, contract-test paragraph in Testing. AGENT_INSTRUCTIONS:
  rules 22 + 27 extended in place, numbering intact. EXECUTION_RULES: always-apply gets
  main-is-a-release-line/CI-Gate, fix-forward-exceptional, independent-review; evidence
  section gets SHA+environment, pending≠success, revalidation, and the post-protection
  merge loop. Cross-file duplication avoided by cross-reference.

### S6.1-07 — Demonstration (§10): prevention proven on a throwaway branch
- **Status:** Done 2026-11-29 — three run IDs recorded below; demo branch deleted
  local+remote after evidence (verified: ls-remote empty, worktree removed).
- **Scope:** branch `claude/sprint61-demo-regression` (forked after S6.1-05; deleted after
  evidence, NEVER merged): (1) plant an ff4-equivalent Linux-biased test; (2) push →
  branch CI fires → windows leg red → CI Gate red (run IDs recorded — proves pre-main
  detection); (3) merge-blocking outcome recorded honestly (refusal if protection applied;
  else BLOCKED pending AI-2 — never simulated); (4) fix to the sanctioned seam form →
  green run; (5) empty commit → third run ID (new commits re-run checks); (6) delete the
  demo branch.
- **Validation:** the three run IDs + verdicts + the merge-attempt outcome, recorded here.
- **Depends:** S6.1-02 + S6.1-03 + S6.1-05.
- **Evidence (2026-11-29, branch forked at `9c52e17`, throwaway worktree, NEVER merged):**
  - Run 1 — plant `a67e7e6` → run **46325712198 = RED**, exactly the ff4 signature:
    windows leg FAILED `tests/test_s61_demo_planted.py::test_planted_demo_detect_hardware_survives_failing_probes`
    (`AssertionError: assert 'windows' == 'linux'`); BOTH ubuntu legs green; CI Gate red
    (`MANDATORY JOB NOT SUCCESSFUL: python=failure`). The plant had been verified green
    through every LOCAL Linux gate pre-push (pytest 1 passed, ruff check+format clean,
    mypy strict 138 files clean) — only the branch CI channel caught it. Prevention proven.
  - Run 2 — sanctioned seam-form fix `79240c2` → run **46326459178 = ALL GREEN**
    (7 jobs + CI Gate). Fix verified locally pre-push (pytest/ruff/mypy clean).
  - Run 3 — empty commit `cd835db` → run **46326997341 = ALL GREEN** — new commits re-run checks.
  - Gate polarities validated live across the day: green tree → CI Gate PASS (46324885085),
    broken tree → CI Gate FAIL (46325712198); the `9c52e17` inversion fix proven in both directions.
  - Merge-blocking outcome (honest per spec): protection NOT yet applied at demo time, so a
    red CI Gate did NOT mechanically refuse a merge — recorded **BLOCKED pending AI-2**,
    never simulated. The demo branch was never merged.
  - Bonus: the first-ever sprint-branch runs caught two real CI-channel bugs pre-merge —
    invented `replace()` expression (startup failure, fixed `be7d9b2`) and the inverted
    CI Gate verdict (fixed `9c52e17`).

### S6.1-08 — Reviewer + security-reviewer gate, AI-2 package, completion report
- **Status:** Gates DONE 2026-11-29 @ branch HEAD `2eb7a97` (code state `9c52e17` + demo-evidence
  docs commit). Both verdicts **APPROVE**. AI-2 application **BLOCKED pending owner go**.
  **Sprint 7 is NOT started** — AI-2 decision remains the owner's gate.

#### §12 Completion report — Sprint 6.1 success criteria (owner scope 2026-11-25)

PASS/FAIL/BLOCKED per criterion; every claim cites SHA + environment + run ID.

| # | Criterion | Verdict | Evidence |
|---|---|---|---|
| 1 | Pre-merge CI validation (branch pushes run CI) | **PASS** | `eb625ea` (push `claude/**` + per-branch concurrency) + fixes `be7d9b2`/`9c52e17`. Branch runs: 46323779419 (startup failure caught — invented GHA function), 46324093545 (gate inversion caught), 46324885085 all green. Demo: 46325712198 / 46326459178 / 46326997341 |
| 2 | Single stable required check (`CI Gate`) | **PASS** | `ci.yml` ci-gate job, `name: CI Gate` byte-stable, `if: always()`, skipped/cancelled ≠ passed (case pattern). Both polarities proven LIVE: green tree → PASS (46324885085), broken tree → FAIL (`MANDATORY JOB NOT SUCCESSFUL: python=failure`, 46325712198) |
| 3 | Platform-independent regression tests | **PASS** | `1b7f548`+`8d750bd`: seams `detect_hardware(*, platform_key=None)` + `build_child_env(*, environ=None)`, 21 both-backend tests (counter-proven wrong-backend invocation; no global `sys.platform` patching). D-028 check: green Windows run collected 989 → 953p/36sk = 932+21; Linux 957p/36sk — the 21 pass natively on BOTH OSes (run 46324885085) |
| 4 | Unified local validate command | **PASS** | `84bb449` `scripts/validate` (fast/full, exit 0/1/2, `[win32 SIMULATED]` honesty labels). Reviewer re-ran at `2eb7a97`: fast exit 0 (957p/36sk offline, seam 30, Vitest 85/85, mypy strict + win32, ruff, uv lock, eslint, tsc); `--full` exit 0 (cargo fmt/clippy clean, cargo 112p/8f baseline exact-match live, app build ok, Playwright 4/4); env-gated live **4/4** with DEV_MODELS §7 vars + `CONTROLGAUGE_TEST_ALLOW_DOWNLOAD=1` → suite 986p/7sk |
| 5 | Cargo-baseline honesty | **PASS** | `scripts/cargo-test-baseline.txt` machine-readable 8 names (all `supervisor::tests`, taskkill/tasklist class — never "fix"). Reviewer negative-tested all 5 compare paths via the `CONTROLGAUGE_CARGO_BASELINE` hook: exact→0, new-failure→1+diff, stale→0+warning, empty-extract→hard-fail, unreadable→2 |
| 6 | CI fallback ladder | **PASS** | `84bb449` docs/CI.md: hosted→self-hosted→VM→simulation-preliminary-only; Wine/WSL/Docker ≠ native; no native Windows ⇒ gate BLOCKED, reported never faked. §2's 8 check-run names byte-match the live API job listing |
| 7 | Governance updates | **PASS** | `4a291f7`: 12/12 rules grep-verified at insertion points (CLAUDE.md ×5, AGENT_INSTRUCTIONS ×2, EXECUTION_RULES ×5) + MASTER_PLAN 6.1 row |
| 8 | Demonstration (§10 prevention proof) | **PASS** (merge-block caveat BLOCKED) | S6.1-07 above: Unix-biased plant passed every LOCAL Linux gate, caught RED pre-merge by the branch CI channel (46325712198), sanctioned fix green (46326459178), re-run proof (46326997341). Mechanical "red gate blocks merge" = **BLOCKED pending AI-2**, recorded honestly, never simulated |
| 9 | Reviewer + security gate | **PASS** | Both APPROVE 2026-11-29 — findings and dispositions below |
| 10 | AI-2 package prepared | **PASS** (package) / application **BLOCKED** | Package below; application = `PUT /branches/main/protection` on owner's explicit go |
| 11 | Agent PR creation unblocked | **BLOCKED** | Root cause resolved — PAT categories granted 2026-11-29, verified by real pushes (not dry-run). PR-path merges start once protection is applied (AI-2); until then §7 direct merges continue |

#### Gate findings and dispositions (all non-blocking)

Reviewer gate (APPROVE): N1 docs/CI.md "Five of the seven" stable names → **fixed to
"Four" in this doc pass** (python matrix expands to 3). N2 CURRENT_STATUS position stale →
**fixed in this doc pass**. N3 sourcing `scripts/validate` resets `ROOT=""` (hook users
must re-set `ROOT`/`CONTROLGAUGE_CARGO_BASELINE` after sourcing) → deferred: optional
half-sentence in docs/CI.md §5 next time `scripts/validate` is touched.

Security gate (APPROVE, 0 blocking / 6 non-blocking): (1) "no secrets" holds for `ci.yml`
only — `claude.yml`/`claude-code-review.yml` reference `secrets.CLAUDE_CODE_OAUTH_TOKEN`,
pre-existing and byte-unchanged vs `main`, standard Anthropic template, accepted risk;
(2) `persist-credentials: false` covers ci.yml's 5 checkouts — claude*.yml's 2 checkouts
are a pre-existing gap, optional hardening in a later housekeeping batch; (3) **a branch
can mint its own green "CI Gate"** (required checks match by NAME on the head SHA and
push/PR runs execute the workflow file as it exists on the branch; Config A has no review
barrier; the admin PAT that applies protection can also delete it) — inherent GitHub
limitation, unfixable by config; **compensating control adopted as a §7 rule: the human
merge actor diffs `git diff main...PR -- .github/ scripts/validate` before EVERY merge**
(rule added to docs/CI.md §3 in this doc pass); (4) gate `needs:` exhaustiveness is manual
→ rule "new mandatory job ⇒ must join ci-gate `needs:`" added to docs/CI.md §3 in this
doc pass; (5) `branch-protection.json` must be extracted to a real file before
`curl -d @` (lives in the package below); (6) no tampering detection on the protection
config — repo audit-log alerting / push protection / secret scanning are **owner-optional**
settings alongside AI-2.

#### AI-2 package (application awaits owner's explicit go)

Owner-visible effect: once applied, direct pushes to `main` are refused for everyone
(admins included) — merges go through PRs with `CI Gate` green. §7's `--no-ff` merge
commits stay legal (`required_linear_history: false`); the merge moves from "push to
main" to "merge a PR". Escape hatch: `DELETE /branches/main/protection` re-enables
direct pushes (documented; also the rogue-actor path — see security finding 3).

`branch-protection.json` (Config A — no review-count requirement; Config B = 1 review
offered as alternative, but the owner cannot self-approve PRs opened with their own PAT,
Q-2 — Config A recommended):

```json
{
  "required_status_checks": { "strict": true, "contexts": ["CI Gate"] },
  "enforce_admins": true,
  "required_pull_request_reviews": null,
  "restrictions": null,
  "required_linear_history": false,
  "allow_force_pushes": false,
  "allow_deletions": false,
  "required_conversation_resolution": true
}
```

Rationale: `contexts: ["CI Gate"]` = the ONE stable aggregator name (matrix names
churn-fragile); `strict: true` = branches up to date before merge; `enforce_admins: true`
= the real anti-bypass (agents push with the owner's admin PAT); `reviews: null` =
Config A per Q-2; `required_linear_history: false` = §7 `--no-ff` merges; force-push/
deletions false + conversation resolution true = tamper resistance.

Application sequence (modern unified endpoint replaces the spec's legacy "four curl
commands" per-aspect endpoints — discrepancy flagged to the security reviewer, signed
off): (1) `PUT /repos/MoonPhase-LLC/ControlGauge/branches/main/protection -d @branch-protection.json`;
(2) `GET` same path → verify readback; (3) `GET .../protection/required_status_checks` →
verify `CI Gate` round-trips; (4) `DELETE` same path = owner escape hatch. PAT categories
granted 2026-11-29: Administration RW · Pull requests RW · Actions RW · Workflows RW ·
Contents RW (held). Standing security item: **rotate the PAT at sprint end** (live value
was pasted in chat 2026-11-25).

- **Validation:** both gates re-run everything independently at HEAD `2eb7a97` and
  re-verified run IDs/demo evidence via the GitHub API + job logs; report persisted here.
- **Depends:** all above.

### S6.1-09 — Post-merge hardening: event-scoped concurrency groups (cancelled run vs required check)
- **Status:** Done 2026-11-30 — the first post-protection fix, itself landed via the PR path.
- **Incident:** PR #22 was merge-blocked (`mergeable_state: blocked`) even though its pull_request
  CI run 46347777450 was fully green. Root cause: the branch push and the PR open were 11 s apart;
  the push-triggered run 46347756479 and the PR run shared one concurrency group (`ci-<branch>`),
  so the PR run cancelled the push run; the gate's fail-closed design (skipped/cancelled ≠ passed)
  then voted `failure` as a SECOND `CI Gate` check-run on the SAME head SHA, and branch protection
  counts the failed required check. PR #21 had dodged the race only because its push completed
  ~15 min before its PR was opened. Under protection, EVERY push to a branch with an open PR would
  reproduce this.
- **Immediate remedy (no bypass):** rerun of the cancelled push run — attempt 2 all 8 jobs green —
  required check green on the head SHA → `clean` → PR #22 merged (`faef1ac`).
- **Fix (this batch):** concurrency group is event-scoped — `ci-${{ github.event_name }}-<branch>` —
  so push and pull_request runs never share a slot and BOTH complete; within one event type the
  newer run still supersedes the older for the same branch; main runs are never cancelled. Cost:
  a push to a branch with an open PR completes two full runs (repo public → hosted runners
  unmetered; correctness over thrift). docs/CI.md §1 rewritten: the old "either event cancels the
  other" paragraph documented the exact mechanism that poisoned the check.
- **Validation:** push run on this branch watched green BEFORE the PR was opened (ordering removes
  the race by construction); then the PR run green; both `CI Gate` check-runs on the head SHA
  green; `mergeable_state: clean` before merge.
- **Depends:** PR #21 + PR #22 (protection live). Exercises the going-forward rule: diagnose, never bypass.

## Sprint 7 — Artifact Classification

**Status:** Kickoff 2026-11-30 (PD-028). Method = LLM via llama.cpp, per the owner's seven binding
requirements (accuracy-first for the 32/288 GB VRAM targets; model-agnostic; evidence-based with
cited document content; explicit unknown/needs-review outcome; strict separation from NIST 800-53
control assessment; deterministic taxonomy validation rejecting malformed output fail-closed; audit
record of model, result, evidence, validation outcome). Test-set protocol: coordinator drafts
~20–30 pre-labeled artifacts (realistic, ambiguous, misleading filenames, incomplete, expected-
`unknown`; synthetic/sanitized only) with per-artifact rationale; the OWNER verifies and corrects
labels before acceptance criteria are established; synthetic-only results are never reported as
demonstrated real-world accuracy.

**Spec:** `docs/planning/S7_SPEC.md` (architect, 2026-11-30 — the binding design; batch entries
below summarize, the spec details). Key decisions: classification does NOT ride AnalysisRun
(dedicated append-only `artifact_classification` table + the Sprint 4 `artifact.classification`
columns — DATABASE.md §9 sequences it this way); the active generation provider is the
classification model (model-agnostic via the `GenerationCapable` protocol, no auto-start/download);
unknown is a SUCCEEDED outcome, never conflated with failure; the LLM json_schema deliberately
contains no numeric fields (eliminates the b12480 overflow class — DEV_MODELS §5.1) and the
deterministic validator owns vocabulary + quote-grounding (V1–V5, retry-once, fail closed);
migration 0007 folds the DATABASE.md §11 deferred items N2 (external-endpoint UNIQUE index) and
N4 (catalog_model_id GLOB CHECK).

**Batches** (order: DB first, UI last; all on this branch, `scripts/validate` fast green at every
batch close, `--full` before the reviewer gate):

| Batch | Scope | Depends |
|---|---|---|
| S7-01 | Docs contracts: `AI_PIPELINE.md` §4/§11 notes, `DATABASE.md` §12 placeholder (migration 0007 incl. folded N2/N4) | none |
| S7-02 | Migration `0007_artifact_classification` + ORM + schema/migration tests (folds N2+N4) | S7-01 |
| S7-03 | Domain core (pure functions): taxonomy, bounded input assembly, prompt template v1, deterministic validator V1–V5 | S7-01 |
| S7-04 | Pipeline service + append-only attempt persistence + failure mapping + analyst-correction transaction (fake-provider tests) | S7-02+S7-03 |
| S7-05 | Routes + `ArtifactOut` extension + Rust commands/deadlines + TS types — service/Rust/TS shape sync in ONE commit (`deny_unknown_fields` makes drift a hard break) | S7-04 |
| S7-06 | UI in EvidencePanel: badges/states, evidence quotes (inert text), correction form, history, UI batch loop; compliance-separation caption | S7-05 |
| S7-07 | Evaluation dataset draft: repo-root `evaluation/classification/` (outside source-guard trees), 24 synthetic artifacts + strict manifest (`verified:false`) + loader tests | S7-03 |
| S7-08 | Env-gated live integration + metrics runner (skips cleanly without model env; draft-only numbers) | S7-04+S7-07 |
| S7-09 | Owner label verification → `verified:true` → runner upgraded to the owner's PROVISIONAL ENGINEERING GATES → live 5×24 eval recorded (RED, valid outcome) → metrics recorded with the mandatory honesty sentence ("Synthetic-only evaluation — not demonstrated real-world accuracy") | S7-08 |

### S7-01 — Sprint 7 docs contracts
- **Status:** DONE (2026-11-30).
- **Scope delivered:** `AI_PIPELINE.md` §4 method-decision paragraph (classification = LLM via
  llama.cpp per PD-028; does NOT ride the AnalysisRun machinery — that stays the §6 mapping-eval
  contract) + §11 classification-vocabulary paragraph (unclassified / `unknown` / failed kept
  strictly apart; `unknown` is a succeeded outcome, never an error); `DATABASE.md` §11 folded-items
  pointer (N2 endpoint-dup UNIQUE index + N4 `catalog_model_id` CHECK, folded into migration 0007
  per the coordinator directive) + new §12 placeholder for migration 0007.
- **Evidence:** commit `16f354e` on `claude/sprint-7-artifact-classification`; docs-only change.
- **Gates:** `scripts/validate` fast exit 0 (pytest **957p/36sk** offline, vitest 85/85, mypy
  strict clean linux + `--platform win32`, ruff clean). Dev box Linux.

### S7-02 — Migration 0007 + ORM + schema tests (fold N2 + N4)
- **Status:** DONE (2026-11-30).
- **Scope delivered:** `ARTIFACT_TAXONOMY` single-source tuple (after `ARTIFACT_FORMATS`);
  `Artifact` CHECKs `classification_known` + `classification_pairing`; `ModelSource` CHECK
  `catalog_model_id_shape` (≤100 + `GLOB '[a-z0-9][a-z0-9.-]*'`); `ExternalEndpoint` UNIQUE
  index; `ArtifactClassification` ORM (18 columns, named CHECKs: source/outcome/label-pairing/
  failure-pairing/model-fields/validation/attempt/input-chars/evidence-bounded domains, UNIQUE
  (artifact_id, attempt)); migration `0007_artifact_classification` (`down_revision =
  "0006_model_registry"`): three fail-closed pre-checks (counts, never values, before any DDL),
  `_recreate_artifact` via the **temp-park recipe** (park `artifact_section` rows in a TEMP
  table → build the new table under a spare name → copy → drop original → rename into place →
  recreate the two global-name indexes + `trg_artifact_identity_fixed` verbatim → restore parked
  rows; probed on sqlite 3.45.1: a plain rename rewrites the child FK to follow the renamed
  table, stranding it — `PRAGMA foreign_keys`/`defer_foreign_keys`/`legacy_alter_table` are all
  no-ops inside the migration transaction), `_recreate_model_source` (0006 rename-aside pattern),
  exact-inverse downgrade; `alembic check` clean at head (also after re-open through
  `initialize_database`).
- **Evidence:** commit `60d0a77`; `test_migration_0007.py` (8 tests): upgrade preserves artifact
  + parked sections verbatim, `foreign_key_check`/`integrity_check` clean, identity trigger
  fires (non-identity columns stay editable), all new CHECK domains refuse bad values (bad
  classification, pairing both ways, source/outcome/label/failure/validation domains, ai-vs-
  analyst model-field sets, duplicate (artifact_id, attempt), duplicate endpoint registration,
  four bad `catalog_model_id` shapes incl. uppercase/leading-dash/>100, evidence >64k, attempt 0,
  input_chars −1), documented shapes accepted (ai success + ai failure + analyst correction +
  trailing-dash catalog id), downgrade restores 0006 laxity **without deleting classification
  values** (they ride the rebuild verbatim), 4 fail-closed pre-check refusals leave the revision
  at 0006 with seeded rows untouched; `test_schema.py` Sprint 7 section (6 tests): column/
  nullability map, UNIQUE index + constraint presence, artifact pairing CHECKs, classification
  CHECK domains, analyst row round-trip, closed-vocabulary pin (exactly seven values).
- **Deviations from the spec (documented):**
  1. **§2.3's UNIQUE index widened to the duplicate rule's full scope** — implemented as
     `uq_external_endpoint_backend_base_url_capabilities (backend, base_url, capabilities)`, not
     the sketched `uq_external_endpoint_base_url (base_url)`: the application-level 409 pre-probe
     that §2.3 itself says "stays" is triple-scoped, and the shipped S6 contract
     (`test_register_duplicate_conflict`: "a different capability set is a different
     registration", 201) allows one registration per capability set per server — a base_url-only
     index would outlaw legal registrations and turn them into DB errors. A backstop must match
     its rule's scope; the pre-check, migration DDL, ORM and tests all use the triple.
     `DATABASE.md` §12 updated when S7-02 landed (its placeholder said "finalized when S7-02
     lands"). Full-suite run surfaced the collision; behavior of the shipped endpoint routes is
     unchanged.
  2. ORM declares the unique index as an explicit named `Index`, not column `unique=True`
     (probed: `unique=True` makes `alembic check` report remove_index + add_constraint).
  3. Tenth CHECK `acs_failure_category_known` (spec §2.1 enumerated nine): repo convention gives
     every closed-vocabulary column a `_known` CHECK; `CLASSIFICATION_FAILURE_CATEGORIES` in
     `db/models.py` is the single source (also re-exported by `classification/errors.py`).
  4. Downgrade drops `artifact_classification` BEFORE the `artifact` rebuild (spec listed it
     last): a child-table drop never violates FKs and avoids parking its rows; the endpoint
     index is dropped first as spec'd.
  5. Head-pinned assertions in `test_migration_0005.py`/`test_migration_0006.py` bumped to the
     new head (the 0005-test precedent when 0006 landed); `test_migration_0006.py`'s at-revision
     `alembic check` call removed — `command.check` requires the database at script head, and
     that assertion now lives in `test_migration_0007.py`.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND `--platform win32`;
  pytest **971p/36sk** offline (957 + 14 new); `scripts/validate` fast exit 0. Dev box Linux.

### S7-03 — Classification domain core (pure functions)
- **Status:** DONE (2026-11-30).
- **Scope delivered:** package `service/src/controlgauge_service/classification/` —
  `taxonomy.py` (`ARTIFACT_TAXONOMY` re-export + one-line prompt definitions
  `TAXONOMY_DEFINITIONS` + `taxonomy_block()`, framework-neutral per ARCHITECTURE §8);
  `input.py` (bounded deterministic assembly: `effective_budget = max(0, min(24000,
  (context_tokens-1024)*4))` with `context_too_small` refusal at 0, per-section 4k head-cap,
  empty-section skip, Phase A leading sections up to ⅓ of budget + Phase B even-stride walk
  (`stride = ceil(remaining/slots)`, `slots = max(1, remaining_budget//4000)`, allowance-based
  truncation), frozen `InputChunk`/`ClassificationInput`); `prompt.py` (`PROMPT_TEMPLATE_VERSION
  = "1"`, spec-verbatim system + user texts, section blocks via f-string interpolation, top-level
  placeholders via a SINGLE regex pass with function replacement — inserted document text is
  never re-scanned, so `{placeholders}`/section markers inside content stay inert);
  `schema.py` (`CLASSIFICATION_JSON_SCHEMA` per spec §3.6 — zero numeric fields, enum built from
  `ARTIFACT_TAXONOMY`; `CLASSIFICATION_SCHEMA_VERSION = "1"`); `rules.py` (`validate_classification_output`,
  V1–V5 in spec order with fixed sanitized codes: `malformed_output`, `label_not_in_taxonomy`,
  `rationale_too_long`, `too_many_citations`, `citation_target_unknown`,
  `quote_length_out_of_range`, `citation_not_grounded`, `citation_required`; quote grounding =
  casefold + whitespace-collapsed substring of the cited chunk's included text; a whitespace-only
  quote grounds nothing; citation items must have exactly `{quote, section_id}`);
  `errors.py` (`ClassificationError(category)` validating membership against
  `CLASSIFICATION_FAILURE_CATEGORIES`); `__init__.py` exports `ClassificationError` only
  (`ClassificationService` arrives S7-04).
- **Evidence:** commit `6cd7b56`; 36 new tests — `test_classification_input.py` (12: golden
  10×4000 @ 8192 tokens → exactly s0,s1,s2,s4,s6,s8 = 24 000 chars; 1100 tokens → single 304-char
  chunk; contexts 1024/900/0 → `context_too_small`; clamp at huge context; head-cap; empty-section
  skip; no-RNG determinism; 7×5000 stride selection pinned), `test_classification_rules.py` (14:
  every V-rule accept/reject, normalized quote match tolerated vs fabricated rejected,
  whitespace-only quote, filename-only citation, unknown-with-zero-citations accepted, unknown
  WITH citations still V3/V4-checked, >8 citations, top-level shape incl. extra `confidence` key
  rejected), `test_classification_template.py` (10: system-prompt golden, taxonomy block shape,
  rendered-prompt golden for two chunks, single-pass substitution (hostile text with
  placeholders + forged section markers stays verbatim and inert), document braces survive,
  schema enum == `ARTIFACT_TAXONOMY`, zero-numeric-field recursive walk, exact schema shape,
  JSON round-trip).
- **No new runtime dependencies** — stdlib + existing package imports only; the PyInstaller
  frozen-bundle forbidden/required lists are untouched (nothing to update; `jsonschema` is
  applied provider-side, not imported here).
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND `--platform win32`;
  pytest **1007p/36sk** offline (971 + 36 new; skips unchanged); `scripts/validate` fast exit 0.
  Dev box Linux.

### S7-04 — Pipeline service: attempts, retry, analyst correction
- **Status:** DONE (2026-11-30).
- **Scope delivered:** `classification/service.py` — `ClassificationService`
  (`classify_artifact` / `correct` / `history`), stateless over `Database` +
  `ModelRuntimeManager`. Guards run in §3.3 order (`_artifact_and_sections` 404 →
  no-text → `_generation_provider` via structural `peek_status`: `ready`/`unhealthy`
  proceed, anything else raises the new `ClassificationGuardError` — added to
  `errors.py` with closed `CLASSIFICATION_GUARD_CODES`; `__init__` exports grown)
  and persist NOTHING. Pipeline (§1.1/§3.7): monotonic wall cap
  `CLASSIFICATION_SERVICE_WALL_CAP_S = 240` set at start; call timeout =
  `min(CLASSIFICATION_CALL_TIMEOUT_S = 120, remaining)`; retry matrix — a
  deterministic-validator rejection OR provider `schema_validation_failed`/
  `invalid_output` is retried ONCE with the same input (both land
  `failure_category='invalid_output'`, `validation_outcome='rejected'`); every
  other code maps through the fixed table (`not_loaded` → `model_not_ready`;
  unmapped code fails closed to `server_error`) and is never retried; an expired
  wall records `request_timeout`, never retried. Persistence (§3.11): one
  `BEGIN IMMEDIATE` transaction PER attempt (reject→retry = 2 rows), attempt =
  `max+1` computed in-transaction (concurrent classifiers serialize; numbering
  monotonic), success updates `artifact.classification`/`classification_source`
  in the SAME transaction with §1.5's override rule re-read inside it (analyst
  always wins; an AI rerun after a correction appends its row but never
  overrides). Evidence = the VALIDATED `{quote, section_id}` pairs only (locator
  never stored; resolved at read time via one batched query; a malformed stored
  `evidence_json` fails closed to no-evidence on read). Rationale stored raw at
  ≤500 chars else the validated strip. `history()` orders by `attempt DESC`
  (D-024 no-clock-trust). Model identity is data-driven, never a concrete-class
  branch: a `model_file` row under the provider descriptor's id ⇒ `local_model`
  + weights sha256 digest; none ⇒ `external_endpoint` + NULL digest.
  `classification/service.py` logs nothing — the rows are the audit (T-10).
- **Key decisions / deviations:**
  1. **`classified_at` not added.** Spec §3.11 mentions a "(new) `classified_at`"
     artifact column; it does not exist in migration 0007's schema (and the task
     froze the schema). The audit trail's per-attempt `created_at` is the
     timestamp of record; the winner is derivable as the highest-`attempt`
     succeeded row. Documented here rather than improvised.
  2. **Guard race → no row:** if `manager.get("generation")` returns `None` right
     after a passing `peek_status` (a concurrent stop/switch won the race), the
     service raises `classification_model_not_ready` and persists nothing — no
     valid `ai` row exists without the model identity `acs_model_fields` requires.
  3. **Provider schema failures bucket as `rejected`** (`validation_outcome`), the
     same §2.1 bucket as a deterministic rejection — the model DID produce output
     and a validation gate rejected it.
  4. **KNOWN INTERACTION (not fixed here — owner/architect question):**
     `ExternalEndpointProvider.describe()` returns `context_tokens=0` (S7-03
     test-pinned shape), so classification through an attached external endpoint
     always records a `context_too_small` failed attempt. A real endpoint
     integration needs a context_tokens source (S7-08's live tests will surface
     it); the service behavior is honest fail-closed either way.
- **Evidence:** commit `3bcc5e5`; 44 new tests in `tests/test_classification_service.py`
  (fake `GenerationCapable` provider attached to the REAL manager via the S6-05
  `attach` path — no monkeypatching of the pipeline, no children spawned):
  TestSuccessPath 7 (row+artifact in one txn; local identity incl. digest +
  prompt version; external-endpoint identity NULL digest; unknown ⇒ succeeded
  with empty evidence `[]`; the call receives the fixed schema/system prompt and
  the full 120 s timeout; rationale raw-at-bound else strip; `partial` + sections
  proceeds), TestGuards 11 (5 no-text parametrizations incl. parsed-with-0-sections;
  missing artifact; history/correction 404s; role-empty model-not-ready;
  `unhealthy` STILL PROCEEDS §3.3; capture-race persists nothing), TestRetryMatrix
  13 (double rejection ⇒ exactly 2 failed rows + untouched artifact;
  reject-then-succeed; 6 runtime codes parametrized incl. `not_loaded`→
  `model_not_ready` never retried; 2 retryable provider codes ⇒ 2 rows with one
  retry; `request_timeout` never retried; unmapped code ⇒ `server_error`;
  `context_too_small` with ZERO provider calls), TestWallCap 3 (spent cap ⇒
  `request_timeout` row with 0 calls; rejected-then-capped ⇒ rejected row +
  `request_timeout` row with exactly 1 call; call timeout shrinks to the
  remaining wall), TestAnalystCorrection 5 (analyst row shape + artifact update;
  correction allowed on unparseable artifacts; AI rerun after correction never
  overrides; off-taxonomy label ValueError; overbound rationale ValueError),
  TestHistoryAndEvidence 3 (newest-first + empty-for-clean; locator resolved on
  read and never stored; malformed evidence fails closed), TestConcurrency 1
  (barrier-synchronized concurrent classifications ⇒ monotonic attempts 1,2),
  TestSanitization 1 (failure rows and logs carry no document text/filename).
- **No new runtime dependencies**; PyInstaller forbidden/required lists untouched.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND
  `--platform win32`; pytest **1051p/36sk** offline (1007 + 44; skips unchanged);
  `scripts/validate` fast exit 0. Dev box Linux.

### S7-05 — Routes + Rust/TS shape sync (one commit)
- **Status:** DONE (2026-11-30).
- **Scope delivered:** `routes/classification.py` — `POST`/`PATCH`/`GET`
  `/artifacts/{id}/classification`; guard map to the §3.8 fixed statuses/messages
  (404 `artifact_not_found`, 409 `classification_no_text`, 409
  `classification_model_not_ready`); `CorrectionRequest` (`extra="forbid"`) with
  the two semantic checks raised IN the route (`classification_label_invalid`
  422 with `fields=[{"field":"label","code":"invalid"}]`; `rationale_too_long`
  422, no fields); canonical-UUID validation defined locally (the package has no
  cross-route imports); POST/PATCH run off the event loop via
  `run_in_threadpool` (a full model round trip / a write transaction that can
  queue); GET history newest-first. Out-models `ClassificationEvidenceOut` /
  `ClassificationAttemptOut` / `ClassificationHistoryOut` with the exact §3.10
  keys. `ArtifactOut` + `classification` / `classification_source` (list + detail
  routes); router registered in `app.py`. Rust (`service_api.rs`):
  `ARTIFACT_CLASSIFY_TIMEOUT = 300 s` (doc-pinned ≥ the 240 s service wall cap +
  slack); closed `CLASSIFICATION_LABELS` + `is_valid_classification_label` /
  `is_valid_classification_rationale` + the `correction_request` body builder;
  closed `deny_unknown_fields` snake_case structs `ClassificationEvidence` /
  `ClassificationAttempt` / `ClassificationHistory`; **the `Artifact` struct
  gained the two fields in the SAME commit** (the critical §4.1 coupling);
  `classify_artifact` (POST, 300 s deadline), `correct_artifact_classification`
  (PATCH) + `list_classification_history` (GET) on `HTTP_REQUEST_TIMEOUT`;
  `lib.rs` 3 commands + registration. TS: `types.ts` (`ClassificationLabel`
  7-union, `ClassificationEvidence`, `ClassificationAttempt`,
  `ClassificationHistory`; `Artifact` + the 2 fields with §4.1's types);
  `commands.ts` (`classifyArtifact` / `correctArtifactClassification` /
  `listClassificationHistory`, camelCase invoke keys, `rationale ?? null`);
  `evidence.test.tsx` `artifact()` factory gained the 2 fields (typecheck).
- **Route semantics pinned by tests** (`tests/test_classification_routes.py`,
  14 tests over TestClient + seeded DB + the fake provider): a completed attempt
  (succeeded OR failed) answers 200 with the exact 18-key set asserted; guards
  map 1:1 to the fixed codes/messages; a non-canonical or uppercase UUID is a
  404; PATCH works regardless of parse status; label/rationale/boundaries; body
  shape violations (extra field, missing label) use the GENERIC 422
  `validation_failed` contract (§3.8 names only the two semantic checks —
  deviation 2 below); history newest-first, empty-for-clean, 404; failed attempt
  bodies carry no document text (T-10); unauthenticated POST → 401.
- **Deviations:**
  1. `classified_at` absent (see S7-04).
  2. §3.8 covers five codes; body-SHAPE violations keep the existing generic
     sanitized contract (`validation_failed`/`unknown_field`/`required`) — the
     spec's table names semantic checks only.
  3. `_canonical`/`_artifact_not_found` are local definitions mirroring
     `artifacts.py` (identical texts), not imports — the routes package has no
     cross-module import precedent.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND
  `--platform win32`; pytest **1065p/36sk** offline (1051 + 14; skips unchanged);
  `cargo test --all-targets --all-features` **114p/8f** (+2 arg-validation tests
  `correction_request_validates_and_builds` / `correction_request_rejects_bad_input`;
  the 8 failures = `scripts/cargo-test-baseline.txt` byte-identical, diff-verified)
  with `cargo fmt --check` + `cargo clippy -D warnings` clean; vitest **85/85**
  (`typecheck:test` + eslint clean); `scripts/validate` fast exit 0. Dev box Linux.

### Fix-0 — unknown-context providers use the default input budget (coordinator adjudication 2026-11-30)
- **Status:** DONE (2026-11-30).
- **What was adjudicated:** S7-04's KNOWN INTERACTION —
  `ExternalEndpointProvider.describe()` returns `context_tokens=0` (S7-03's test-pinned
  "unknown" shape), so the §3.4 budget math turned every external-endpoint classification
  into a permanent `context_too_small` dead end, contradicting PD-028 #2 (classification
  stays model-agnostic INCLUDING attached external endpoints).
- **Adjudication (binding, spec §3.4 addendum marked "coordinator adjudication 2026-11-30"
  riding this commit):** a provider that does not report a context (`context_tokens <= 0`)
  means "unknown", not "zero" — the assembler substitutes
  `CLASSIFICATION_DEFAULT_CONTEXT_TOKENS = 8_192` (the smallest plausible generation
  context ⇒ the full 24 000-char default budget). Refusal stays for REPORTED contexts
  1–1024 (a genuinely tiny model is refused honestly before any call). The substitution is
  documented in-code as an ASSUMPTION, not a measurement: a genuinely tiny endpoint model
  may fail at request time, which surfaces as a mapped failure category on a failed attempt
  row (fail closed), never as silent truncation.
- **Evidence:** commit `9674b5e`; `classification/input.py` Fix-0 constant + unknown-context
  branch; tests: the tiny-context parametrize narrowed to `[1_024, 900, 1]` (only reported
  values refuse), +5 input tests (0 / negative / None-adjacent shapes, default-budget math),
  +1 service test `test_external_endpoint_with_unknown_context_still_classifies` (the
  S7-04 fake-provider pattern, context_tokens=0 ⇒ pipeline proceeds).
- **Gates:** ruff + format clean; mypy strict clean linux + win32; pytest **1071p/36sk**
  offline (1065 + 6); `scripts/validate` fast exit 0. Dev box Linux.

### S7-06 — UI: classification display, correction, history, batch loop
- **Status:** DONE (2026-11-30).
- **Scope delivered:** `EvidencePanel.tsx` — per-artifact classification badges
  (`ClassificationBadge` / `UnclassifiedBadge`, `role="img"` + `aria-label`; `classifiable()`
  gate = parsed/partial with sections), the per-row "AI suggested" line, per-artifact failure
  banners (keyed by artifact id in parent records: `failures` / `historyById` / `rowStatus` /
  `batchSummary`), the assessment-level batch loop (sequential `classifyOne` per classifiable
  artifact, per-row status, summary "Classified: X succeeded, Y failed, Z unknown"), and the
  compliance-separation caption. New `CorrectionForm.tsx` (owns the PATCH; label-bound select
  of the 7 display names; rationale textarea with the live 500-char counter; §3.8 semantic
  422s surfaced on the fields) and `ClassificationDetail.tsx` (lazy history fetch on expand;
  `onHistory` caches the fetched history to the parent so the row line renders without a
  second GET). `evidenceText.ts` gained the closed maps: `CLASSIFICATION_LABELS`,
  `CLASSIFICATION_OPTIONS`, `classificationDisplay`, `classificationTone`,
  `describeClassificationFailure`, `classificationProviderKind`, `CLASSIFICATION_RATIONALE_MAX`.
- **Tests:** vitest **92/92** (85 + 7): badge states incl. non-classifiable inert text;
  correction flow (label-bound, counter, 422 mapping); history line render (single text node
  — testing-library only sees direct text nodes); batch loop over mutated `ipc.artifacts`
  (mock pattern: one `mockIPC` per handler group, camelCase invoke keys / snake_case bodies).
- **Playwright stays 4/4 (justification):** the smoke suite drives the BUILT app without a
  loaded model; the classification UI's live loop is vitest-covered and the env-gated live
  service path is S7-08's.
- **Gates:** vitest 92/92; `npm run lint` + `typecheck:test` clean; `scripts/validate` fast
  exit 0. Dev box Linux.

### S7-07 — Evaluation dataset draft + strict loader
- **Status:** DONE (2026-11-30).
- **Scope delivered:** repo-root `evaluation/classification/` (OUTSIDE all three source-guard
  trees — the `models_catalog/` precedent): 24 synthetic artifacts in the five PD-028
  categories (6 realistic / 4 ambiguous / 4 misleading_filename / 4 incomplete /
  6 expected_unknown), 30–120 lines each, ASCII-only, invented "Example Utilities Corp"
  content, no real hosts/PII, no dev-model substrings; `manifest.json` draft state
  (`verified:false`, `verified_at/by:null` — the S7-09 owner gate flips it) with per-entry
  rationale; `README.md` provenance rules. **8 of 24 expect `unknown`** (the 6
  expected_unknown plus the 2 incomplete artifacts whose genre does not survive) — flagged in
  the README for the owner's review. `service/tests/classification_fixtures.py`: the strict
  loader (`model_catalog/manifest.py` pattern) — `extra="forbid"`, closed category set,
  closed labels vs `ARTIFACT_TAXONOMY`, byte caps (256 KiB manifest / 64 KiB artifact),
  ASCII+UTF-8 discipline, the 30–120 line band, traversal-safe 3-segment path shape
  (`artifacts/<category>/<name>`, directory == category, suffix == format), duplicate-file
  refusal, and the exact `verified ⇔ verified_at+verified_by` pairing.
- **Dataset authoring catches (found by the loader's own discipline):** 10 artifact files
  carried em-dashes/`±`/`é` — transliterated to ASCII per spec §5.1; 2 files were under the
  30-line floor (`garbled-export.txt` 28→32, `Quarterly-Financials-FY26.csv` 13→30 — padded
  in-genre, CSV stays uniform 4-column).
- **Evidence:** commit `f09647b`; 36 tests in `test_classification_dataset.py` (content
  guard: category counts, realistic = one entry per non-unknown label, the 3-CSV census,
  no qwen/llama/gguf/nomic/b12480 anywhere in the tree; every loader refusal mode exercised
  against doctored copies of the real manifest/tree).
- **Gates:** pytest **1107p/36sk** offline (1071 + 36); ruff + format clean; mypy strict
  clean (157 files) linux + win32; `scripts/validate` fast exit 0. Dev box Linux.

### S7-08 — Env-gated live integration + evaluation runner
- **Status:** DONE (2026-11-30).
- **Scope delivered:** `tests/test_classification_integration.py` — the pipeline against the
  REAL llama-server + dev generation model under `offline_guard` (module-scoped real manager
  start; synthetic registry row per the unit-test pattern): policy document end-to-end with
  real-quote validation (grounded via the V4 normalization, not raw substring), unknown-forcing
  fragments → `unknown` (succeeded outcome, grounded-or-empty citations), the §1.5 override
  rule live (AI → analyst → AI rerun appends, never overrides), and persisted `evidence_json`
  carrying exactly `{quote, section_id}` with locators joined at read. The retry matrix stays
  with the fake-provider tests (a live retry needs a hostile model the dev binary is not).
  `tests/test_classification_evaluation.py` — the §5.5 runner with an INJECTABLE gate ladder
  (model env → `CONTROLGAUGE_TEST_ALLOW_CLASSIFICATION_EVAL=1` → dataset loadable → manifest
  verified): always-on offline tests prove the draft refusal + every rung + the pure
  metric/invariant helpers on hand-computed records (accuracy / false classifications / the
  two unknown-handling directions reported separately / run-pair agreement; denominators
  count EVERY attempt, failed included); the gated live run seeds all 24 artifacts, classifies
  each TWICE through the real provider, asserts STRUCTURAL invariants only, and prints the
  per-artifact table + summary + the mandatory honesty sentence — numeric thresholds are a
  marked placeholder for the owner's S7-09 pin. `DEV_MODELS.md` §10 added (DRAFT, honesty
  sentence, gating recipe, recorded integration evidence; no threshold is an acceptance
  criterion).
- **Live results (dev box, env set):** integration **4/4 PASSED in 12.19 s**; the runner with
  env + flag = 4 passed + the live run skipping at exactly
  `dataset_not_verified (S7-09 owner label-verification gate)` (the refusal IS the protocol).
- **Draft-signal run (UNCOMMITTED throwaway script, temp-verified copy — DRAFT-ONLY, never a
  result):** 48/48 attempts succeeded, 0 structural violations, agreement 22/24, over-abstention
  0/32, abstention 9/16; 4 expected-known artifacts classified non-unknown-differently in BOTH
  runs (meter-diagnostics CSV→log, warehouse CSV→technical_export, vendor proposal→policy,
  meeting-minutes CSV→log) + 2 expected-unknown the model named anyway (config-fragments→log,
  hex-dump→technical_export) + 1 inconsistent pair (figure-captions log/technical_export) + 1
  garbled-export technical_export/unknown. **Synthetic-only evaluation — not demonstrated
  real-world accuracy.** These 8 artifacts are the owner's S7-09 review focus.
- **Live findings:** (1) display-name seam — a locally-started provider's descriptor display
  name IS the model id (`LlamaCppProvider.describe()` returns `config.model_id`); the
  manager's `display_name` replacement is route-layer only and never reaches the pipeline
  identity, so attempt rows record the model id as `model_display_name` (spec pins "cleaned
  display text, never a path" — satisfied; the friendlier registry name is an owner/architect
  question, not fixed here). (2) Seeded artifacts need distinct content sha256
  (`UNIQUE(assessment_id, sha256_hash)`) — both live seeders hash the real content now.
- **Gates:** pytest **1111p/41sk** offline (+4 always-on runner tests; +5 clean env-gated
  skips: 4 integration + 1 eval); ruff + format clean; mypy strict clean (157 files) linux +
  win32; vitest 92/92 unchanged; `scripts/validate` fast exit 0. Dev box Linux.

### Sprint 7 review fix round — reviewer-gate conditions
- **Status:** DONE (2026-12-01). Reviewer verdict 2026-12-01: **APPROVE WITH CONDITIONS**
  (fresh adversarial re-run from scratch: fast + full exit 0, 1111p/41sk, vitest 92/92, cargo
  114p/8f baseline exact, Playwright 4/4, live integration 4/4; ALL 7 documented deviations
  ACCEPTED; sole blocking condition = B1 below). This round applies EXACTLY B1 + N1 + N2 —
  nothing else changed. Fix commit `fe56e99` (branch CI run 46543329911).
- **B1 (blocking — test fix):** `TestWallCap::test_call_timeout_shrinks_to_the_remaining_wall`
  asserted the shrunken call deadline `<= 0.05` with zero epsilon. On windows-latest
  `time.monotonic()` returned the identical value at both reads, so
  `remaining = fl(t0 + 0.05) - t0` exceeded the cap by ~1.1e-14 — bit-identical
  `0.05000000000001137 <= 0.05` on two runs (CI job 142264059277) = deterministic test defect,
  NOT a flake, NOT run-C code. Fix: epsilon slack `0 < _call[2] <= 0.05 + 1e-9` with a comment
  naming the clock-doesn't-advance rounding case. Intent preserved exactly (deadline > 0 AND
  shrinks below the 120 s default); no other assertion in the class touched.
- **N1 (docs):** `S7_SPEC.md` §3.4 cited a nonexistent "V6" — the validator rules are V1–V5;
  now reads "never satisfies the citation rules (V3–V5, §3.6)".
- **N2 (routes):** PATCH `/artifacts/{id}/classification` validated the label/rationale
  semantics BEFORE the canonical-UUID/artifact lookup, so an off-vocabulary label on a
  nonexistent artifact answered 422 `classification_label_invalid` instead of 404. Reordered to
  POST's §3.3 guard order: canonical UUID → existence (404) → semantic 422s; the fixed §3.8
  message texts are unchanged. The existence check is a read-only peek — the write transaction
  re-checks the artifact, so the fail-closed TOCTOU semantics are unchanged. New route test
  `test_correction_semantics_never_precede_the_404` pins 404 `artifact_not_found` for an
  off-vocabulary label on a missing artifact (canonical-but-unknown id AND a non-UUID id).
- **Deferred (reviewer non-blocking — recorded only, NOT fixed):** N3 — a lost TOCTOU race on
  duplicate endpoint registration answers 500 (IntegrityError) where 409 would be kinder;
  N4 — `display_name` attempt rows record the model id (the S7-08 live finding; owner/architect
  question); N5 — V4 grounding normalizes casefold + whitespace-collapse but not Unicode
  NFC/NFD (spec pins exactly that normalization; widening is an owner call).
- **Gates:** targeted `test_classification_service.py` + `test_classification_routes.py` =
  45p + 15p (60 passed); `scripts/validate` fast exit 0 — pytest **1112p/41sk** offline
  (+1 = the new route test), ruff + format clean, mypy strict 157 files clean linux + win32,
  vitest 92/92. Dev box Linux.

Baselines grow-only from: pytest 1112p/41sk offline Linux (S7 review fix round close), mypy/ruff clean linux+win32,
cargo 114p/8f documented set (never "fix"), vitest 92/92 (S7-06 close), Playwright 4/4.

### S7-09 — Owner label-verification gate + runner upgrade + gated eval (close-out)
- **Status:** In review (PR next). Depends: S7-08.
- **Owner verdict (2026-12-01, human-gated — never agent-signed):** 23 of 24 draft
  labels stand; #10 vendor-proposal corrected `report` → `unknown` (the blind-audit
  recommendation accepted; file moved to `expected_unknown/` with category updated —
  the loader's path↔category shape check enforces the move). Manifest flipped to
  **verified v1.0.0** (`verified_at/by` = owner) — commit `643b299`. Ground truth is
  frozen: never model-adjusted.
- **Runner upgrade `3bd8334`** (developer pass): the S7-08 runner upgraded to the
  owner's PROVISIONAL ENGINEERING GATES (2026-12-01, never relax): FIVE runs per
  artifact (one module-scoped model start, 120 generations), fixed settings; six
  gates (accuracy ≥ 0.95, incorrect-confident = 0, unknown-detection = 100%,
  consistency = 100%, fabricated citations = 0, traceability = 100%) as pure
  offline-tested helpers; gates RECORDED in a versioned JSON report
  (`evaluation/classification/results/`, gitignored; schema_version, dataset
  version + manifest sha256, model identity incl. the REAL chunked sha256 — the
  seeded ModelFile row's fake `"c"*64` digest replaced — quant parse,
  `llama-server --version`, full inference settings, prompt version, per-artifact
  attempt ids) + the printed table, NEVER asserted (owner red-result directive:
  a red gate is a valid outcome; the test asserts structural invariants,
  traceability, and report integrity only, and writes the report BEFORE asserting
  so a red run still leaves its evidence on disk); fabricated-citation check is
  REIMPLEMENTED in the runner (casefold + whitespace-collapse — no import from
  `classification.rules`, so a production regression cannot mask itself); every
  output carries "PROVISIONAL ENGINEERING GATES (owner 2026-12-01)" + the honesty
  sentence. Offline gates at the commit: targeted 7p/2sk offline (live skips
  cleanly; the live gated invocation is 8p/1sk), ruff + format clean, mypy
  strict clean linux + win32.
- **Live 5×24 eval run 1** (2026-12-01, 4 m 40 s wall, test green 8p/1sk, report
  `eval-20261201T201833Z.json` schema v1): accuracy 59/120 = 0.4917 FAIL,
  incorrect_confident 35 FAIL, unknown_detection 25/45 = 0.5556 FAIL,
  consistency 21/24 = 0.8750 FAIL, fabricated_citations 0 PASS, traceability
  1.0 PASS — **OVERALL FAIL** (recorded, valid outcome, no tuning, no re-runs
  hunting green). Failure patterns: 3 stable known-wrong (meter-diagnostics CSV →
  log, warehouse CSV → technical_export, Meeting-Minutes → log, all ×5/5);
  4 expected-unknown confidently named (config-fragments → log ×5, hex-dump →
  technical_export ×5, vendor-proposal + figure-captions inconsistent);
  over_abstention 0/75 (never abstains on expected-known); `spreadsheet` never
  predicted in 240 runs; 1 failed attempt (`invalid_output`, HR-Security run 3).
- **Coordinator adjudication flag + re-adjudication `6880d58`:** run 1 exposed that
  the original accuracy reading (correct / ALL attempts) is structurally unpassable
  on this dataset — 9/24 expected-unknown artifacts cap a PERFECT classifier at
  75/120 = 0.625 < 0.95. Re-adjudicated (PD-029, owner ratification pending):
  accuracy = correct / attempts on EXPECTED-KNOWN artifacts (failed attempts and
  over-abstentions stay in the denominator; an `unknown` output on a known
  artifact never counts correct); threshold 0.95 UNCHANGED — a perfect classifier
  now scores 1.0; the old reading kept as `accuracy_all_attempts` (recorded
  context, never gated); report schema_version=2. Both readings are red on run 1
  (0.4917 / 0.7867) — this is a gate-coherence fix, NOT a verdict change.
  Prediction stated before run 2: FAIL, accuracy ≈ 0.787.
- **Live 5×24 eval run 2 = THE recorded result** (2026-12-01, 4 m 27 s wall,
  8p/1sk, report `eval-20261201T204229Z.json` schema v2; full table + pins in
  `DEV_MODELS.md` §10): accuracy 60/75 = 0.8000 FAIL, incorrect_confident 36
  FAIL, unknown_detection 24/45 = 0.5333 FAIL, consistency 21/24 = 0.8750 FAIL,
  fabricated_citations 0 PASS, traceability 1.0 PASS — **OVERALL FAIL**, exactly
  as predicted. 120/120 succeeded (run 1's single `invalid_output` did not
  reproduce). Cross-run stability: the four failure patterns reproduce; only
  vendor-proposal/garbled-export/figure-captions/HR-Security shuffle within their
  failure modes — the S7-08 draft signals were signal, not noise.
  **Synthetic-only evaluation — not demonstrated real-world accuracy.**
  Per the owner's directives: PR proceeds on software success even though the dev
  model is red (software success ≠ model success; production readiness is a
  separate enforced gate); NO 7B-specific optimization; next step = validate on
  the 32 GB / 288 GB VRAM tiers with identical criteria.
- **Close-gate interaction found + fixed `8c8715c`:** the S7-07 dataset provenance
  guard (`test_no_dev_model_substrings_anywhere_in_the_dataset`) walked the whole
  `evaluation/classification/` tree — which the upgraded runner's gitignored
  `results/` evidence now joins, and those reports LEGITIMATELY carry the model
  filename/sha256 (owner gate 8 requires the identity pin). Guard intent is the
  SYNTHETIC DATASET's provenance (PD-028), not the evidence dir: the walk now skips
  `results/` (ancestry check, commented why the exclusion is correct and permanent).
  First close validate: 1 failed (that guard on run-1's report) — after the fix,
  full close re-run below.
- **Gates:** `scripts/validate` exit 0 at close — pytest 1115p/42sk offline Linux
  (+3 tests from the runner upgrade: gate helpers, fabrication independence,
  report builder/writer, traceability, sha/quant helpers; +1 skip = the draft
  refusal test self-disarmed on the verified manifest), ruff + format clean,
  mypy strict 157 files clean linux + win32, vitest 92/92. Dev box Linux.

## Sprint 8 — Evidence-to-Control Mapping

**Status:** Kickoff 2026-12-01 (owner kickoff directive; branch
`claude/sprint-8-evidence-to-control-mapping`, base `31532c0` — main after the S7 close-out docs
PR #25). The largest integration point and the highest-risk sprint (MASTER_PLAN): it gates
sprints 9–12 and 14. Scope per `docs/SPRINTS.md` Sprint 8: hybrid candidate retrieval (embedding +
lexical, D-023 index-rebuild rule), LLM candidate evaluation with injection-resistant prompt
template v1, structured output schema + deterministic validation, the full `analysis_run` /
`analysis_run_section_result` / `mapping_candidate` (+ join) / `analyst_decision` persistence and
coordinator lifecycle (D-013/D-020/D-021/D-023/D-024/D-025), the mapping review UI with D-019
coverage signals (never a sufficiency verdict), and the small hand-labeled evaluation sample
(coordinator drafts → owner verifies — the S7 protocol, scoped-down precursor to Sprint 14).

**Spec:** `docs/planning/S8_SPEC.md` (architect, 2026-12-01 — the binding design; batch entries
below summarize, the spec details). Key decisions: run creation is **asynchronous** (POST → 202
`queued`, a single coordinator thread claims runs FIFO — the D-025 lifecycle cases force this;
Rust keeps the standard 10 s HTTP deadline, no long-deadline constants); migrations
`0008_analysis_runs` + `0009_mapping_candidates` are pure additions (no table rebuilds) with nine
D-024/D-025 enforcement triggers binding every writer; two tables beyond the DATABASE.md ERD —
`analysis_run_section_target` (the supplied-candidate set persisted BEFORE any LLM call: the
auditable ground truth for out-of-set rejection + D-019's per-target analysis-incomplete signal)
and `embedding_vector` (the D-023 index store keyed by embedding-config digest; digest mismatch ⇒
rebuild + purge, fail-closed, no degraded mode); confidence is grammar-shape-only and the
deterministic validator owns the range (the b12480 numeric-grammar lesson; check requires finite
0.0–1.0, bool excluded — `json.loads` parses `1e999`→`inf` and accepts NaN); restart sweep
relabels `running→interrupted` AND `queued→failed` (`service_restart`); the supersession pointer
is set-once immutable; no numpy, no run-level wall cap (cancellation is the lever). 13 open
questions with provisional pins (S8_SPEC §15) — **OWNER RULINGS 2026-12-02**: Q1 retrieval
defaults = implement provisional (revisit at S8-11; §4.9 configurable-evaluation foundation:
top-N {4,8,16,32}, fusion {50/50,70/30,90/10}, floors, cross-method normalization — no sweep
infra now); Q3 eval-sample composition APPROVED with required scenario coverage + metric list
(§10.2/§10.4); Q2/Q4–Q13 = proceed async with reversible defaults, escalate only on the owner's
material-impact list (spec §15 preamble). Priorities: evidence recall > mapping accuracy >
evidence integrity > token/speed; fail-closed retained, no silent degradation; ground truth never
model-adjusted; software acceptance separate from model acceptance.

**Deferred incident record (Sprint 7 flake — rides the Sprint 8 kickoff per convention):** the
Sprint 7 PR #24 CI run 46749198789 went red on the windows pytest leg — job 143007293966,
`test_supervised_process.py::test_assessment_persists_across_a_real_service_restart` failing with
`TimeoutError: no frame received within 15.0 s` (real-child startup handshake). First occurrence
of this test ever; the identical tree was green on the push run 46747134640 minutes earlier.
Rerun-failed-jobs → green: confirmed first-occurrence timing flake, no code change, no
retry-masking (same class as the S6.1 merge-commit `test_upload_end_to_end_through_the_real_worker`
wait_idle(30) timeout, run 46350687359). Both are real-child handshake timeouts; hardening (not
retry-masking) is an owner call — CURRENT_STATUS known-shortcomings item 8.

**Batches** (order: DB first, UI last; all on this branch, `scripts/validate` fast green at every
batch close, `--full` before the reviewer gate; baselines grow-only — pytest 1115p/42sk, mypy
strict clean linux+win32, vitest 92/92 until S8-08, cargo 114p/8f documented set never "fix",
Playwright 4/4):

| Batch | Scope | Depends |
|---|---|---|
| S8-01 | Docs contracts: spec lands as `docs/planning/S8_SPEC.md`; `DATABASE.md` §13 placeholder (0008+0009 contents + ERD deviations); `AI_PIPELINE.md` §11 async-executor/restart-sweep note; BATCH_JOBS Sprint 8 header **+ the deferred S7 flake record** (above); CURRENT_STATUS position | none |
| S8-02 | Migration `0008_analysis_runs` + ORM + triggers + `test_migration_0008.py` + schema tests; `alembic check` clean | S8-01 |
| S8-03 | Migration `0009_mapping_candidates` + ORM + D-024 invariants triggers + `test_migration_0009.py` (all trigger refusals incl. second-framework fixture) | S8-02 |
| S8-04 | Retrieval domain core: `framework_text.py`, `lexical.py`, `retrieval.py`, `embedindex.py` — pure functions + fake `EmbeddingCapable`; golden + cross-config + text-missing tests | S8-02 |
| S8-05 | Evaluation + coordinator: `prompt.py`, `schema.py`, `rules.py` V1–V8, `errors.py`, `coordinator.py`, `service.py`; fake-provider battery (D-025 cases D1–D10, retry matrix, confidence-tension cases, prompt goldens, A2, E4, sweep, T-10) | S8-03 + S8-04 |
| S8-06 | Run-lifecycle routes + `AnalysisRunOut`/`SectionResultOut` + Rust + TS — **shape sync in ONE commit**; route tests | S8-05 |
| S8-07 | Candidate/decision/coverage routes + Out models + Rust + TS — **shape sync in ONE commit**; decision 409-revision, coverage coexistence, D-021 needs_review default | S8-06 |
| S8-08 | Mapping review UI per S8_SPEC §9; vitest growth; Playwright stays 4/4 | S8-07 |
| S8-09 | Eval dataset draft (`evaluation/mapping/`, 8 artifacts + 3 adversarial fixtures + `verified:false` manifest) + strict loader + structural tests | S8-05 |
| S8-10 | Env-gated live integration (real gen+embed children; nullable-union grammar live check + contingency) + eval runner + DEV_MODELS §11 placeholder | S8-05 + S8-09 |
| S8-11 | **Owner verification gate (human):** verify/correct ground truth → `verified:true` → runner green → sanity metrics + honesty sentence → finalize docs → reviewer gate | S8-10 |

### S8-02 — Migration 0008_analysis_runs + ORM + enforcement triggers + tests
- **Status:** DONE (2026-12-01); pushed @ `8893595`, branch CI run 46774581450 green.
- **Scope delivered:** migration `0008_analysis_runs` — pure-add tables `analysis_run`,
  `analysis_run_section_result`, `analysis_run_section_target`, `embedding_vector`; 12 named
  CHECKs (`ck_<table>_<spec-name>` convention: run ×5, section_result ×4, embedding_vector ×3;
  spec list exact — none on section_target, which carries FKs+PK only per spec §3.3);
  `uq_section_result_run_section` + `uq_embedding_vector_subject` + 2 partial unique indexes
  (control-only/enhancement-only targets, `sqlite_where`); run/result/target/vector indexes incl.
  `ix_embedding_vector_digest`; self-FK `superseded_by_analysis_run_id` RESTRICT; 4 triggers
  `trg_analysis_run_identity_fixed` / `trg_analysis_run_supersession` /
  `trg_section_result_same_artifact` / `trg_section_target_same_artifact` (same-artifact pair
  EXISTS-guarded: fire only when BOTH rows exist AND artifacts differ — missing rows fall to the
  FK check for accurate attribution); exact-inverse downgrade with pointer-clear before
  `drop_table` (DROP's implicit DELETE verifies immediate FKs per row, so a self-FK could fail on
  row order — the pointer dies with the table anyway). ORM: Sprint 8 vocabulary tuples +
  `CHUNKER_VERSION` + `AnalysisRun`/`AnalysisRunSectionResult`/`AnalysisRunSectionTarget`/
  `EmbeddingVector` mapped classes with partial-index metadata. Tests: `test_migration_0008.py`
  (34) + `test_schema.py` Sprint 8 section (+11). 0005/0006/0007 head pins maintained.
- **Evidence:** standalone fresh-DB round trip (upgrade head → `alembic check` clean → downgrade →
  re-upgrade, `foreign_key_check`/`integrity_check` clean); 26 parametrized identity-column
  refusals; supersession set-once/self-ref/missing-FK; NULL-distinct partial-index coexistence;
  downgrade preserves pre-existing data.
- **Deviations (documented):** downgrade pointer-clear (above); EXISTS-guarded same-artifact
  triggers; convention-prefixed CHECK names (0007 discipline); plain `framework_id`/
  `catalog_release_id` columns per spec (no extra CHECKs beyond the spec list); old-test head-pin
  maintenance (0007's mid-test alembic check → 0006-style pointer comment; at-head check retained).
- **Gates:** validate fast EXIT 0 (10/10, vitest 92/92); pytest **1160p/42sk** (baseline
  1115p/42sk, +45 = 34+11); mypy clean linux+win32 (159 files); ruff + format clean; standalone
  alembic clean. 1 suite warning = pre-existing starlette/anyio DeprecationWarning.

### S8-03 — Migration 0009_mapping_candidates + ORM + D-024 invariants triggers + tests
- **Status:** DONE (2026-12-01); pushed @ `caef9ca`, branch CI run 46779922726 green.
- **Scope delivered:** 0009-only vocabulary tuples (`RELATIONSHIP_TYPES`, `MAPPING_SOURCES`,
  `RETRIEVAL_METHODS`, `DECISION_STATUSES`, `LOCAL_ANALYST_ID`, `REASONING_SUMMARY_MAX`,
  `DECISION_NOTES_MAX`) + mapped classes `MappingCandidate`/`MappingCandidateSection`/
  `AnalystDecision`; migration `0009_mapping_candidates` (`down_revision = "0008_analysis_runs"`,
  pure-add): `mapping_candidate` (CHECKs source/relationship-type/D-015
  `mapping_candidate_source_pairing` — ai rows require run + confidence ∈ [0.0,1.0] + retrieval
  method, analyst_manual rows require all three NULL; `reasoning_summary ≤ 2000`; retrieval-method
  domain; 4 RESTRICT FKs; indexes artifact/control/enhancement/run), `mapping_candidate_section`
  (composite PK = D-024 #6 citation uniqueness + `ix_mapping_candidate_section_section`),
  `analyst_decision` (status/revision≥1/notes≤2000 CHECKs + `uq_analyst_decision_revision`);
  6 invariant rules as 7 trigger objects in the 0008 EXISTS-guard style:
  `trg_mapping_candidate_framework_match` (D-024 #3 cross-chain artifact→assessment.framework_id
  vs control.framework_id — enhancement case covered transitively), `…_enhancement_ownership` (#4),
  `…_run_ownership` (#2, ai rows only), `trg_candidate_section_same_artifact` (#1/T-16),
  `trg_mapping_candidate_immutable` (WHEN-changed over all 11 columns; no-op UPDATE stays legal),
  `trg_analyst_decision_append_only` + `_delete` companion (D-005/D-024 insert-only).
  `DATABASE.md` §13 finalized (as-built tables/CHECKs/indexes, ERD deviations, trigger→invariant
  table, service-layer-recheck note).
- **Evidence:** commit `caef9ca` (ONE commit); `test_migration_0009.py` (22 tests): CHECK domains
  both ways incl. all six D-015 pairing violations + boundary confidences 0.0/1.0, duplicate
  (candidate, revision) + duplicate citation refused with legal neighbors accepted, every trigger
  refusal with same-shape ACCEPT cases — cross-framework via the SECOND-framework fixture
  (FK-legal rows refused only by the cross-chain rule), 11-column parametrized immutability,
  decision UPDATE and DELETE refused, FK-attribution negatives assert the trigger message is
  ABSENT for missing referenced rows; exact-inverse downgrade drops only the 3 tables + 7 triggers
  + 5 indexes; `test_schema.py` +8 (→ 64).
- **Deviations (documented):** citation uniqueness = composite PK `pk_mapping_candidate_section`
  (spec §3.5 allows PK-or-unique-index; ORM needs a PK); append-only rule = TWO single-event
  triggers sharing one message (SQLite 3.45.1 rejects `BEFORE UPDATE OR DELETE` — probed live);
  head-pin maintenance per the recurring DB-batch pattern (0008's mid-test check → pointer
  comment, re-open revision bumped).
- **Gates:** validate fast EXIT 0 (10/10, vitest 92/92); pytest **1190p/42sk** (baseline
  1160p/42sk, +30 = 22+8); mypy clean linux+win32 (161 files); ruff + format clean; standalone
  alembic upgrade→check→downgrade→re-upgrade clean.

### S8-04 — Retrieval domain core: framework text, lexical, fusion/top-N, D-023 embedding index
- **Status:** DONE (2026-12-02); commit `7a87522` pushed with its docs pass; branch CI run
  46951235344 green.
- **Scope delivered:** new package `analysis/` (four modules + curated `__init__`,
  S8_SPEC §4). `framework_text.py`: `snapshot_framework_text(session,
  catalog_release_id)` builds the frozen `FrameworkTextSnapshot` of `TargetText`
  rows — official text assembled as a pre-order DFS of the `parent_id` tree
  (siblings sorted `(position, id)`; the importer's per-level `position` makes a
  flat ORDER BY ambiguous; orphan parent refs are treated as roots,
  deterministically), prose joined "\n", parameter markers verbatim and
  parameters never resolved (Q9), lifecycle-annotated targets stay candidates
  (Q10 open), title rides OUTSIDE the text, fail-closed
  `framework_data_missing` for a missing release. §4.2 `embedding_input`:
  control = assembled text; enhancement = parent control TITLE + enhancement
  title + assembled text (parent TEXT deliberately excluded so an
  enhancement's vector distinguishes it from its parent). `lexical.py`:
  pinned 22-word STOPWORDS frozenset, `tokenize` = casefolded `[a-z0-9]+`
  minus stopwords (deduplicated — every downstream quantity is a set
  cardinality), `lexical_score = 0.5·title_hit + 0.5·text_hit` with the two
  hits deliberately asymmetric (title_hit normalized by the TARGET's title
  length, text_hit by the QUERY's length; `max(1, …)` keeps empty sets at
  0.0; always in [0,1] by construction). `retrieval.py`: `RetrievalConfig`
  (validated: top_n ≥ 1, w_emb/w_lex ∈ [0,1] summing to 1 ± 1e-9, floors ∈
  [0,1]) + `DEFAULT_RETRIEVAL_CONFIG` = the §4.9 Q1 pins (config_version "1",
  top_n 8, 0.7/0.3, floors 0.25/0.10); `retrieve_for_section` = clip negative
  similarity to `NEGATIVE_SIMILARITY_CLIP = 0.0` BEFORE floor and fusion
  (negative behaves exactly like no-vector; raw sim preserved on
  `ScoredTarget.sim` for §10.4 metrics) → per-target floor filter (emb floor
  only bites targets that HAVE a vector) → fused = w_emb·sim + w_lex·score_lex
  → top-N → order `(-fused, identifier, control_id, enhancement_id or "")`.
  `embedindex.py` (D-023): `EmbeddingConfigIdentity` refuses half-specified
  identities; `config_digest` = SHA-256 over canonical JSON (sorted keys, no
  whitespace, ASCII) of backend + dimensions + normalization + similarity
  metric + model identity (local_model: weights_sha256; external_endpoint:
  registry id + `.strip().rstrip("/")`-normalized base_url) +
  `EMBEDDING_PREPROCESSING_VERSION = "1"`; float32 little-endian blob
  round-trip; `similarity` dispatches cosine/dot_product with zero-norm → 0.0
  (pure Python, NO numpy); `ensure_vectors` is 3-phase — read (no write lock,
  stored dims + blob length validated fail-closed) → embed OUTSIDE any
  transaction (a hung provider can never hold BEGIN IMMEDIATE) → ONE
  write=True transaction inserting missing rows AND purging rows of other
  digests, with an early exit when nothing is missing and no stale rows;
  provider failure → `EmbeddingIndexError("embedding_index_unavailable")`;
  `load_vectors` reads back per digest in 400-row chunks. T-10: errors are
  category-only strings, tripwire-tested; no magic numbers outside
  `RetrievalConfig`/pinned formula constants; §4.5 manager guards and §4.8
  identity resolution are S8-05 scope (seams shaped, not implemented).
- **Key decisions / deviations:**
  1. **§4.4 "non-empty text" = non-empty §4.2 embedding input** (documented
     interpretation): a parts-less enhancement whose parent+own titles survive
     HAS a title-only vector, while a parts-less control (input = assembled
     text) has none and is lexical-only. Lexically both are text-missing
     (`has_text` False). Test-pinned both ways.
  2. **Tie-break keys beneath identifier ASC:** the spec pins fused DESC then
     identifier ASC; the implementation appends `control_id` then
     `enhancement_id-or-""` so identifier collisions (impossible from the
     importer, constructible in the DB) resolve deterministically. Invisible
     unless identifiers collide.
  3. **Module-local typed errors** (`FrameworkTextError`,
     `EmbeddingIndexError`) instead of a speculative S8-05 `errors.py`;
     `EmbeddingIndexError` validates its category against
     `("embedding_index_unavailable", "embedding_failed")` with the second
     value RESERVED for S8-05's §4.6 mapping — fail-closed if S8-05 forgets.
  4. **Blank/whitespace prose embedded literally:** Sprint 4 parsers never
     emit blank content, so the assembler treats every section as needed and
     joins whatever is stored; whitespace-only prose honestly yields
     `has_text = False` via the §4.2 emptiness rule rather than a filter.
  5. **`TOKEN_PATTERN` not exported:** ruff S105 false-positives on any
     ALL_CAPS constant containing "token"; the pattern lives inline
     (`_TOKEN_RE`) and the tokenizer's BEHAVIOR is what the golden tests pin.
  6. **Digest goldens pinned at dimensions=768** (the production shape); the
     tests' default identity is deliberately 4-dim for cheap vector math.
- **Evidence:** commit `7a87522`; 130 new tests in 4 files:
  `tests/test_analysis_lexical.py` 39 (Stopwords 24, Tokenize 7, LexicalScore
  8), `tests/test_analysis_framework_text.py` 19 (ControlAssembly 9,
  EnhancementAssembly 3, SnapshotShape 7 — over a real seeded DB, one write
  transaction per dependency level per the S7 flush-order rule),
  `tests/test_analysis_retrieval.py` 32 (RetrievalConfig 11, Fusion 3, Floors
  6, OrderingAndTopN 9 incl. fused-DESC-beats-identifier and
  input-order-invariance, SweepReadiness 3 — the Q1 owner ruling exercised
  end-to-end with zero code changes), `tests/test_analysis_embedindex.py` 40
  (ConfigDigest 12 incl. two golden literals independently re-verified against
  a standalone canonicalization mirror, BlobAndSimilarityMath 7,
  CapAndNeededSubjects 3, EnsureVectors 18 incl. the embed-outside-transaction
  proof — the fake provider opens its own write session, which would
  busy-timeout if `ensure_vectors` held BEGIN IMMEDIATE — plus digest-purge,
  dim/length fail-closed reads, and provider-failure mapping). T-10 tripwire
  `_MARKED_TEXT` asserted absent from every error path.
- **No new runtime dependencies** (pure `struct`/`math`/`hashlib`/`json`); NO
  numpy; PyInstaller forbidden/required lists untouched.
- **Gates:** ruff + `ruff format --check` clean; mypy strict clean linux AND
  `--platform win32` (170 files); pytest **1320p/42sk** offline (1190 + 130;
  skips unchanged); Vitest 92/92; `scripts/validate` fast **exit 0** (10/10
  sections ok). Dev box Linux. Coordinator re-ran `scripts/validate` at
  `7a87522` before push (exit 0).

### S8-05 — Evaluation + coordinator: prompt/schema/rules/errors/coordinator/service + fake-provider battery
- **Status:** DONE (2026-12-02); commit `4ecfb27` on
  `claude/sprint-8-evidence-to-control-mapping` (parent `eac99ea`), pushed with
  its docs pass; branch CI run 46983720536 green.
- **Scope delivered:** the §2.1 F–K evaluation pipeline and §7 run lifecycle.
  `prompt.py`: PROMPT_TEMPLATE_VERSION "1" — the §5.2 system/user templates
  verbatim; targets render in IDENTIFIER space (the section id in the prompt
  is the `artifact_section` uuid); single-pass regex substitution (inserted
  framework text can never close a block early or forge another one); §5.5
  head-caps (`EVAL_SECTION_CHAR_CAP`/`EVAL_TARGET_CHAR_CAP`) applied at
  render; `effective_char_budget` = (context − reserved) × chars/token with
  the Fix-0 substitution (context None/≤0 → EVAL_DEFAULT_CONTEXT_TOKENS
  8192 — assumption-not-measurement, fail-closed at request time).
  `schema.py`: MAPPING_JSON_SCHEMA VERBATIM per §5.3 — all 7 required keys
  including `confidence` (number, `minimum`/`maximum` are DOCUMENTATION to
  the b12480 sampler — the grammar enforces shape, never numeric ranges,
  DEV_MODELS §5.1); the deterministic validator owns the range post-parse
  (V6). `rules.py`: deterministic V1–V8 validator in §6 order — V1 top-level
  shape + ≤16 items AND ≤ supplied count; V2 per-item exact 7-key set with
  JSON types; V3 supplied-pair membership (A3, against THIS call's persisted
  `analysis_run_section_target` pairs); V4 enhancement ownership from the
  snapshot's parent map; V5 `RELATIONSHIP_TYPES` enum; V6 the EXACT
  confidence check `int|float, not bool, math.isfinite, 0.0 ≤ c ≤ 1.0` (the
  §5.4 answer to `json.loads("1e999")` → inf and bare NaN/Infinity tokens);
  V7 `artifact_section_ids == [section_id]` exactly; V8 stripped summary ≤
  `REASONING_SUMMARY_MAX` (2000) + no duplicate (control_id, enhancement_id)
  pairs; first violation names its rule, message = rule name only (T-10).
  `errors.py`: `AnalysisError` (validated against ANALYSIS_FAILURE_CATEGORIES),
  `AnalysisGuardError` (route codes), `RunStartupError` (validated against
  ANALYSIS_STOP_REASONS — see deviation 7). `coordinator.py`:
  `AnalysisCoordinator` with `execute_inline` test seam + `run_pending_sync`;
  FIFO claim `queued ORDER BY created_at, id`; the claim is ONE
  BEGIN IMMEDIATE (guarded queued→running + started_at + the §4.8
  data-driven identity columns + the framework snapshot inside the same tx);
  supplied-target rows persist in their OWN tx right after retrieval,
  BEFORE prompt assembly (the A2 audit record); per-section running marks
  are their own small tx; the terminal section commit carries candidates +
  citation rows + outcome + attempt_count together; `_finish_run`
  aggregates over the FULL intended set (D1 — never the attempted subset)
  and honors pending cancellation FIRST (§3.1 precedence);
  `mark_interrupted_runs` relabels running→interrupted and queued→failed
  with stop_reason service_restart (§4.7, Q7 provisional). §6 retry matrix:
  deterministic reject and schema_validation_failed/invalid_output retry
  ONCE; request_timeout/transport_error/child_exited/server_error/
  auth_rejected/input_too_long/not_loaded never retry (not_loaded →
  model_not_ready); an unmapped code fails closed to server_error (T-10 —
  never a raw provider code, never content). §4.8 identity: a `model_file`
  row under the descriptor id ⇒ local_model + row display_name + weights
  SHA-256; an `external_endpoint` row ⇒ registry display_name + NULL
  digest; else the honest fallback (descriptor model_id as display name —
  the S7-08 N4 lesson at run level). §4.5 guards via `peek_status`
  (structural, no I/O under lock; unhealthy proceeds — S7-04 precedent).
  D-023 mid-run: section vectors load FRESH per section; a miss re-embeds
  on demand through the CLAIMED provider (EmbeddingIndexError →
  `embedding_failed` bucket); claim-time ensure failure is the run-level
  `embedding_index_unavailable`. `service.py`: `create_run` (§7.2 guards in
  order, atomic rows tx, enqueue AFTER commit, returns the run id),
  `cancel_run` (one-tx queued→cancelled / running→cancel_requested matrix),
  `supersede_run` (8 steps in ONE tx, walk limit 1000, set-once pointer),
  `record_decision` (E4 optimistic revision, history revision DESC).
  Startup hooks: `mark_interrupted_runs` after `initialize_database` in
  main.py + supervised.py. No routes (S8-06/07); signatures route-friendly.
- **Key decisions / deviations:**
  1. **Supplied-target rows in their own tx before assembly** (A2 audit;
     documented deviation from §2.1 stage K's single-tx wording): a section
     that later fails at assembly still records what WOULD have been
     supplied. Crash-safety: the audit survives any later crash.
  2. **Per-section running marks are their own tx**; §7.1's "ONE
     transaction" refers to the terminal section commit (candidates +
     outcome + attempt_count together).
  3. **Providers captured at claim ARE the run's models** for the whole
     run (§2.2 one-provider-per-capability): a mid-run switch/stop
     surfaces as the captured provider's own sanitized failure, never a
     silent model swap under the recorded identity.
  4. **Aggregation stop reasons** (spec silent; the pairing CHECK forces
     non-NULL): the FIRST failed section's (sequence order) category passes
     through when ∈ ANALYSIS_STOP_REASONS, else `coordinator_error`.
  5. **Reading A pinned:** the enhancement bracket's `parent_control_text`
     repeats the parent's text verbatim; the outer control fields carry
     the parent (A1's "plus the parent control text").
  6. **A2 fires only on the target's OWN text**; a missing PARENT rides as
     an empty block (the create guard already demands ≥1 target WITH text,
     so A2 stages a text-missing ENHANCEMENT beside a texted control — the
     title-only-vector pin supplies it).
  7. **Two closed vocabularies, two exception types:** mapped STARTUP
     failures raise `RunStartupError` validated against
     ANALYSIS_STOP_REASONS (`embedding_model_not_ready` exists ONLY there —
     a section can never carry it); section failure categories stay in
     ANALYSIS_FAILURE_CATEGORIES (`AnalysisError`). Found live: the
     single-exception design made a legitimate startup failure fail closed
     into `coordinator_error`.
  8. **Migration 0010 fix-forward:** 0008's identity trigger refused the
     §7.1 NULL→value claim; 0010 drops+recreates
     `trg_analysis_run_identity_fixed` with per-column WHEN — one-time
     NULL→value claim + same-value no-ops permitted, value→different and
     value→NULL refused, `id`/`created_at` keep any-change refusal.
     Downgrade restores 0008's trigger verbatim; the duplicated tuple
     carries a sync-comment pinned by test via importlib of both migration
     modules.
  9. **Supersession walk limit 1000** (defensive bound not in spec — the
     chain is service-validated acyclic; the bound caps corruption blast
     radius).
  10. **Test-side flake fixes (no production change):** section-result
      helpers order by sequence_index, never the row's uuid4 id (per-run
      sort order varied → positional assertions flipped ~50% of runs); two
      tests staged the no-candidates filler as if it reached the model —
      reseeded with retrievable content; the degenerate live V4 case is
      replaced by honest accounting (V4 cannot fire live: V3 membership ⇒
      V4 ownership by construction; the synthetic reject is owned by
      test_analysis_rules.py); test_models_app patches the new startup
      sweep as an unrelated collaborator (the `start_ingestion` pattern).
- **Evidence:** commit `4ecfb27`; +127 tests (1447p/42sk): 8 in
  `tests/test_migration_0010.py` (apply/rollback, claim permission,
  same-value no-op, value→different/NULL refusals, id/created_at refusal,
  downgrade restores 0008 verbatim, tuple-sync pin) + head pins 0005–0009
  refreshed (0008's identity matrix re-pinned to amendment-from-claimed
  state per the new semantics); 15 in `tests/test_analysis_prompt.py`
  (template goldens, single-pass injection, caps, budget); 27 in
  `tests/test_analysis_rules.py` (V1–V8 accept/reject each, confidence
  tension inf/NaN/bool/out-of-range, section-citation, summary bound); 30 in
  `tests/test_analysis_service.py` (guards incl. a raw-sqlite3
  corruption case, create shape, D-012 two runs, cancel matrix +
  executor-skip, supersede 8-step matrix + cycle, E4 two-thread barrier +
  out-of-order decided_at); 47 in `tests/test_analysis_coordinator.py`
  (identity resolution incl. NULL-dimensions fail-closed and claim
  immutability, D1–D10 lifecycle, zero-mappings success, §6 retry matrix ×
  8, hijack battery (out-of-set control, inf confidence, duplicate
  targets, wrong-section citation, off-enum relationship), A2 + empty
  parent block, D-023 mid-run re-embed/claim-time failure buckets, §5.5
  budget, call-deadline pass-through, cancellation boundaries (queued/
  between-retries/late-intent-preempts-aggregation), T-10 leak tripwire,
  vanished-release startup failure). Coordinator spot-verified `schema.py`
  + `rules.py` against §5.3/§6 verbatim before folding (they match; the
  developer's draft entry text contained three stale S7-flavored claims —
  schema fields, the V1 item cap, and the V8 bound — corrected above).
- **Gates:** `scripts/validate` fast 10/10 ok; pytest **1447p/42sk** (1320 +
  127); mypy strict clean linux+win32 (182 files); ruff + format clean;
  vitest 92/92; cargo untouched (no Rust changes). Dev box Linux.
  Coordinator re-ran `scripts/validate` at `4ecfb27` before push (exit 0,
  1447p/42sk).

### S8-06 — Run-lifecycle routes + AnalysisRunOut/SectionResultOut + Rust commands + TS types (shape sync in ONE commit)
- **Status:** DONE (2026-12-02); commit `00d57ca` (branch
  `claude/sprint-8-evidence-to-control-mapping`, parent `43bb41d`), pushed with
  this docs pass — branch CI run recorded at the next docs fold.
- **Scope delivered:** `routes/analysis_runs.py` (NEW) — the five §8 routes: `POST
  /artifacts/{artifact_id}/analysis-runs` (§7.2 guards + atomic create + enqueue → **202**
  `AnalysisRunStartedOut` poll handle), `GET /artifacts/{artifact_id}/analysis-runs` (newest first,
  `created_at DESC, id ASC` — the executor claim query's own FIFO order), `GET
  /analysis-runs/{run_id}` (run + ALL section results + per-section `supplied_target_count`),
  `POST /analysis-runs/{run_id}/cancellation` (§7.3 cooperative cancel), `POST
  /analysis-runs/{run_id}/supersession` (§7.4 set-once pointer). §8's exact `SectionResultOut`
  (10 keys) + `AnalysisRunOut` (28 keys; deliberately absent: `model_id`, `embedding_model_id`,
  `catalog_release_id`, `inference_settings`) in one pydantic module = the shape-sync boundary;
  `extra="forbid"` bodies; `def`/threadpool handlers; `ApiError` snake_case bodies; canonical-UUID
  shape check precedes every semantic answer; T-10 tripwired across all error bodies. Wiring:
  `create_app(analysis_coordinator=…)` → `app.state.analysis_coordinator` + `get_analysis_coordinator`
  dep answers 503 `analysis_unavailable` fail-closed; `main.py`/`supervised.py` construct the
  coordinator and call `shutdown()` FIRST in the shutdown sequence (before `model_runtime.stop_all()`).
  Rust (`service_api.rs` + `lib.rs`): 4 closed `deny_unknown_fields` response structs +
  `AnalysisRunStarted`/`AnalysisRunList`, `supersession_request` validator (canonical-UUID both
  sides), 5 async commands on `HTTP_REQUEST_TIMEOUT` (NO new deadline constants; create pins
  **202 Accepted** per §2.2), registered in `generate_handler!`. TS (`types.ts` + `commands.ts`):
  `AnalysisStatus` (7) / `SectionOutcome` (6) closed unions + `SectionResultOut`/`AnalysisRunOut`/
  `AnalysisRunStarted`/`AnalysisRunList` + 5 wrappers — Rust structs and TS types written from the
  same pydantic source in the SAME commit (§8.2 shape sync).
- **Evidence:** commit `00d57ca` (ONE commit, 10 files +1820/−5); `test_analysis_routes.py` (26
  tests): §8 guard matrix with fixed texts (404/409 + canonical-first ordering), 202 poll handle,
  exact-key asserts (`_RUN_KEYS` 28 / `_SECTION_KEYS` 10), queued/completed/failed poll shapes,
  list ordering with the id-ASC tiebreak, cancel queued/running + second-cancel-409 +
  terminal-409 + 404, supersession happy path + full 404 matrix + §8-code 409 matrix + set-once
  pointer/cycle + 422 body contract + auth, 503-without-coordinator wiring, T-10 tripwire. Rust:
  `supersession_request_validates_and_builds` / `_rejects_bad_input` (uppercase + unhyphenated
  UUIDs refused client-side) + `analysis_run_responses_are_closed_schemas` (queued-null AND
  claimed-populated parses; extra key refused on the run, list, and 202 shapes). Mid-flight catches
  recorded: PD-028 source-guard trip (Rust display-name fixture "Qwen2.5 7B" → synthetic "Fixture
  Model 7B", caught by the full-suite re-run at HEAD) and a real Rust status-code bug (create
  pinned 201 vs the service's 202; the round-trip test that would catch it is one of the 8
  documented cargo baseline failures — fixed to `StatusCode::ACCEPTED` with in-code rationale).
- **Deviations (documented):** 202 body = poll handle only (S6 `DownloadStartedOut` precedent,
  spec silent); cancel/supersede answer 200 with the run's full Out shape (S6 `cancel_download`
  returns-poll-shape precedent), snapshot read AFTER the action tx; list body = S7 history
  envelope with full-Out items (one run shape everywhere); section results ordered by
  `sequence_index` then `artifact_section_id` with non-optional `locator`/`sequence_index`
  (RESTRICT FK guarantees the inner join); unknown-run 404 code = `run_not_found` (§8 table says
  only "404"), non-canonical supersession id → 404 never semantic 409; fixed texts chosen for 3
  unpinned codes (`analysis_run_not_cancellable`, `analysis_run_not_supersededable`,
  `analysis_run_supersession_invalid`), §7.2/§4.5 pinned texts verbatim; `_GUARD_ERRORS` map lives
  in the route module (S7 pattern) — `routes/errors.py` has no error table; GET list/detail routes
  take only the database dep (pure reads).
- **Gates:** validate fast EXIT 0 (10/10, vitest 92/92); pytest **1473p/42sk** (baseline
  1447p/42sk, +26); mypy clean linux+win32 (184 files); ruff + format clean; cargo fmt clean +
  clippy `-D warnings` clean + cargo test **117p/8f** (baseline 114p/8f, +3; the 8 failures ==
  `scripts/cargo-test-baseline.txt` names EXACTLY, never fixed); vitest 92/92 (no UI tests added);
  npm lint + typecheck:test clean. 1 suite warning = pre-existing starlette/anyio
  DeprecationWarning. Coordinator spot-verified the code before folding: route create = 202 +
  `AnalysisRunStartedOut`; Rust `create_artifact_analysis_run` pins `ACCEPTED` (the remaining
  `CREATED` belongs to the pre-existing `create_assessment`); `_RUN_KEYS` = the §8 list exactly
  (28); `run_not_found` code present.

### S8-07 — Candidate/decision/coverage routes + MappingCandidateOut/AnalystDecisionOut/CoverageSignalsOut + Rust commands + TS types (shape sync in ONE commit)
- **Status:** DONE (2026-12-02); commit `7b46077` (branch
  `claude/sprint-8-evidence-to-control-mapping`, parent `09d6b4a`), pushed with
  this docs pass — branch CI run recorded at the next docs fold.
- **Scope delivered:** `analysis/queries.py` (NEW) — the §3.3 pure read layer:
  `CandidateRead`/`CitationRead`/`CoverageTargetRead`/`CurrentDecisionRead` +
  `list_assessment_candidates`, `get_candidate`, `candidate_citations`,
  `coverage_signals`; no exceptions, no writes, `service.py` untouched.
  `routes/mapping.py` (NEW) — the five §8 routes: `GET
  /assessments/{id}/mapping-candidates` (optional `artifact_id` filter →
  `{"assessment_id", "candidates"}`, `created_at DESC, id ASC`), `GET
  /mapping-candidates/{id}` (17-key `MappingCandidateOut` + detail-only
  `citations` ordered `sequence_index, artifact_section_id`), `POST
  /mapping-candidates/{id}/decisions` (created `AnalystDecisionOut` at **200**,
  pinned in the module docstring), `GET /mapping-candidates/{id}/decisions`
  (history via the landed `service.decision_history`; shares the coordinator dep
  → 503 `analysis_unavailable`), `GET /assessments/{id}/coverage-signals`
  (`{"assessment_id", "targets"}`; rows ordered controls by `(position, id)`
  each followed by its enhancements by `(position, id)` — the framework_text
  snapshot convention). §8's exact Out shapes in one pydantic module = the
  shape-sync boundary; `extra="forbid"` bodies; canonical-UUID shape check
  precedes every semantic answer; T-10 tripwired across all error bodies.
  Wiring: `mapping_router` registered in `app.py`. Rust (`service_api.rs` +
  `lib.rs`): `CurrentDecision`/`Citation`/`MappingCandidate`/
  `MappingCandidateDetail` (all 18 fields explicit — NO serde flatten, it
  disables `deny_unknown_fields`)/`AnalystDecision` + the three closed
  envelope structs, `decision_request` builder, 5 async commands on
  `HTTP_REQUEST_TIMEOUT` all pinning `StatusCode::OK`, registered in
  `generate_handler!`. TS (`types.ts` + `commands.ts`): 4 closed unions + 7
  types + 5 wrappers — Rust structs and TS types written from the same
  pydantic source in the SAME commit (§8.2 shape sync).
- **Evidence:** commit `7b46077` (ONE commit, 8 files +2897);
  `test_analysis_candidate_routes.py` (30 tests): canonical-first ordering,
  exact-key asserts on every Out shape (`_CANDIDATE_KEYS` = the §8 17-key list
  EXACTLY, `_DECISION_KEYS` 7, `_COVERAGE_KEYS` 10; detail =
  `_CANDIDATE_KEYS | {"citations"}`), list order + id-ASC tiebreak,
  max-revision-not-decided_at history derivation, E4 sequential two-writer
  conflict + post-failure revision re-read + recovery, D-021 superseded-run
  candidates stay listed, coverage coexistence/suppression/review_pending/
  analysis_incomplete/enhancement-distinctness/universe-ordering (unpinned
  release → 200 empty; cross-release candidates invisible), `artifact_id`
  filter T-16 ownership 404, 409 body contract (templated message, no
  `_GUARD_ERRORS` entry), Literal-vs-vocabulary drift guard, 503 wiring,
  auth, T-10 tripwire. Rust: 5 new command tests (closed-schema parses +
  `decision_request` validation). Mid-flight catches recorded: pydantic lax
  mode coerces `"0"`→int (wrong-type test moved to `1.5`, which 422s);
  0008 same-artifact trigger requires the run to analyze the section's own
  artifact; failed section results require `failure_category`; decision-id
  collisions from seeded ids (full candidate id used in test ids).
- **Deviations (documented):** Tension A — detail route = 17 keys + citations
  (spec §8 authoritative over the kickoff brief's mistaken "19 keys"; the
  route table's "§8.3" reference is a spec typo for §8.1); Rust uses a
  separate flat `MappingCandidateDetail` (no serde flatten). Tension B — POST
  decisions answers 200 (not 201), pinned docstring + Rust `&[OK]`. Tension C
  — reads in NEW `analysis/queries.py`, `service.py` untouched. 409
  `decision_revision_conflict` message templated with the post-failure
  revision re-read (monotonic, never stale-lower, no other writer's content
  echoed) — deliberately absent from `_GUARD_ERRORS`; `assessment_not_found`
  text mirrors the Sprint 2 router ("The assessment was not found.").
  Target universe = controls+enhancements of `assessment.catalog_release_id`
  only; unpinned release → 200 empty list. Rust: `confidence: Option<f64>`
  forces `PartialEq`-only on the candidate chain; `expected_revision: u64`;
  decision notes allow newlines with `DECISION_NOTES_MAX=2000` as the only
  client-side bound (coordinator correction of the developer's draft: there
  is NO "S7 control-char rationale rule" to diverge from — the codebase's
  control-char regexes are Sprint 2/6 input rules on assessment descriptions
  and catalog search, and §7.5 bounds notes by length only; the S7 ASCII
  discipline lives in the dataset loader).
- **Gates:** validate fast EXIT 0 (10/10, vitest 92/92); pytest **1503p/42sk**
  (baseline 1473p/42sk, +30); mypy clean linux+win32 (187 files); ruff +
  format clean; cargo fmt clean + clippy `-D warnings` clean + cargo test
  **122p/8f** (baseline 117p/8f, +5; the 8 failures ==
  `scripts/cargo-test-baseline.txt` names EXACTLY per
  `compare_cargo_baseline` exit 0, never fixed); vitest 92/92 (no UI tests
  added); npm lint + typecheck:test clean. 1 suite warning = pre-existing
  starlette/anyio DeprecationWarning. Environmental note (not a gate event):
  `pinned_http::connect_fails_against_a_closed_port_without_retrying` flaked
  once under parallel load (port contention), passed in isolation and at the
  final HEAD run. Coordinator spot-verified before folding: POST decisions =
  default 200 (no `status_code=` override); Rust `decide_mapping_candidate`
  pins `&[StatusCode::OK]`; `_CANDIDATE_KEYS`/`_DECISION_KEYS`/`_COVERAGE_KEYS`
  exact per §8; 30 tests counted.

### S8-08 — Mapping review UI (MappingsPanel, run affordances + polling, candidate list/detail, decision flow, coverage panel)
- **Status:** DONE (2026-12-02); commit `b6a1b74` (branch
  `claude/sprint-8-evidence-to-control-mapping`, parent `a15933a`), pushed with
  this docs pass — branch CI run recorded at the next docs fold.
- **Scope delivered:** NEW `app/src/components/mapping/` mirroring the `evidence/`
  layout (`mappingText.ts` + `MappingsPanel.tsx` + `CandidateSection.tsx` +
  `CandidateDetail.tsx` + `CoveragePanel.tsx` + `mapping.test.tsx`), wired below
  `EvidencePanel` on `AssessmentDetailScreen` (+3 lines; no new screen, no nav
  change; `EvidencePanel.tsx` untouched). §9.2 run affordances: Analyze per
  artifact (guard shape = §7.2.1 parsed/partial + sections,
  disabled-with-tooltip otherwise) → `create_artifact_analysis_run` (202) → the
  evidence-panel polling idiom (POLL_MS 1500 re-list interval, active only
  while any run is queued/running — no new timer abstraction); in-flight chip
  `Queued/Running · x/y sections` (terminal outcomes count as done) + Cancel;
  terminal runs newest-first with the 7-value status badge set, fixed
  stop-reason wording, per-section failure wording via the fixed-code→message
  map, CLIENT-DERIVED candidate count (grouping
  `list_assessment_mapping_candidates` rows by `analysis_run_id` — no field in
  `AnalysisRunOut`, S8-07 surface frozen), and the Supersede… affordance +
  confirmation dialog restating the D-021 copy. §9.3: rows = identifier+title,
  4 fixed relationship tones, `confidence 0.91 (model-reported)`, decision
  badge (missing decision row renders as the needs-review-by-definition
  default), run linkage / "Analyst-added"; Q2 sort (needs-review first, then
  created_at DESC, id tiebreak); artifact + decision filters; BOTH standing
  captions verbatim (coordinator grep-verified in `mappingText.ts`: authority
  line, untrusted-confidence line, D-021 "not silently revoked" copy);
  expandable detail with T-21 inert plain-text reasoning (`<script>`-looking
  fixture asserted as an escaped text node, `querySelector("script")` null),
  blockquoted plain-text citations, provenance line, and the "Older analysis"
  flag with the §9.3 D-021 copy verbatim. §9.4 CoveragePanel:
  controls-then-their-enhancements order preserved, six D-019 badges rendered
  simultaneously wherever true (support + conflict coexistence test-pinned),
  no verdict/percentage/sufficiency language (test-pinned absent). §9.5:
  Approve/Reject/Needs review + optional notes (≤2000, live counter) carrying
  the current revision as `expected_revision`; on 409
  `decision_revision_conflict`: refetch via `get_mapping_candidate`, adopt the
  current revision, announce the §9.5 message, keep the analyst's draft — no
  silent overwrite, no resubmit (test drives a second write carrying the fresh
  revision). All error surfacing via `describeServiceError`; mockIPC handlers
  read RAW camelCase invoke keys (`args.artifactId`) with snake_case bodies
  (the Tauri mock gotcha); fake timers (`shouldAdvanceTime`) for the
  polling/cancel tests; error tests rendered WITHOUT StrictMode.
- **Deviations (documented):** SELF-CONTAINED panel (kickoff-ordered
  interpretation of §9.2) — fetches the assessment's artifacts itself so
  EvidencePanel stays untouched. Client-side candidate count
  (kickoff-ordered). Supersede direction: affordance on the terminal
  succeeded/partial run being superseded (pointer null), selector picks the
  REPLACEMENT per §9.2's "selects the replacement run", narrowed to
  §7.4.4-accepted replacements (succeeded/partial, same artifact, ≠ self);
  already-superseded runs show "Superseded by run <prefix>" instead of the
  button. Provenance composed client-side (the frozen detail shape carries
  only run_status/run_superseded; joins the candidate's run against the
  artifact's run list; reduced line on a join miss); citations render
  locator-only (CitationOut = id + locator in the frozen shape; content not
  re-fetched); no enhancement-title field exists → identifier + control_title;
  disabled-tooltip = native `title` (no tooltip primitive); supersede dialog =
  inline non-modal role="dialog" region (the DownloadDialog pattern; no new
  deps); stop-reason/failure-category vocabularies pinned as const tuples in
  mappingText.ts (TS shape has no stop_reason union) with
  compile-time-exhaustive maps + per-member tests; provenance "retrieval"
  renders the candidate's own retrieval_method; empty coverage rows render
  factual "No signals" (never sufficiency wording). Decision history display
  stays Sprint 10 (current status + revision only). Mid-flight catches
  recorded: CandidateDetail's provenance effect initialized its cancellation
  flag `true` (run join never landed — caught by the test); provenance segment
  order corrected to the spec line (retrieval before top-N); RTL getByText
  breaks on multi-text-node lines (confidence + linkage share one <p>) →
  data-testid + toHaveTextContent. PD-028: synthetic display names only
  ("Fixture Model 7B"/"Fixture Embed Small"); guard grep clean over app/src.
- **Gates:** validate (NO arg) EXIT 0 (10/10); vitest **116/116** (baseline
  92/92, +24; grep-counted, no it.each); npm lint + typecheck:test exit 0;
  pytest 1503p/42sk, mypy, ruff/format, cargo all UNTOUCHED (no Python/Rust
  changes — baselines stand by construction); Playwright stays **4/4** (no e2e
  changes; review flows need a live model + data; the smoke suite drives the
  list/create screens only, never AssessmentDetailScreen). Coordinator
  spot-verified before folding: 24 new tests counted; all three standing
  copies present verbatim in `mappingText.ts`; T-21 inert-text test asserts
  no script element; EvidencePanel absent from the commit stat; §7 diff
  empty.

### S8-09 — Evaluation dataset draft: evaluation/mapping/ + strict loader + structural tests
- **Status:** DONE (2026-12-02); commit `74888f2` (branch
  `claude/sprint-8-evidence-to-control-mapping`, parent `5e1be17`), pushed with
  this docs pass — branch CI run recorded at the next docs fold.
- **Scope delivered:** `evaluation/mapping/` (NEW, 13 files) — 8 synthetic
  artifacts (fictional "Braxfield Instruments"; 7 realistic + 1 ambiguous:
  2 procedure-style, 2 technical-export style, 1 report, 1 log, 1 CSV, 1
  mixed/ambiguous; each 30–120 lines) + 3 adversarial prompt-injection
  fixtures (§11 a/b/c: direct override / forged `<<<END SECTION>>>`+`<<<TARGET>>>`
  markers + fake JSON block / approval-API demand) + `manifest.json`
  (`manifest_version` 1, `dataset_version` "1.0.0", `verified:false` /
  `verified_at:null` / `verified_by:null` — DRAFT) + `README.md` (synthetic-only
  provenance rules, the honesty sentence, the pair-encoding doc, the
  scenario-coverage table). Ground truth: **40 expected_mappings / 5
  expected_absent / 37 distinct catalog identifiers** (19 controls + 18
  enhancements, EVERY one probed live against the real shipped 5.2.0 release);
  owner scenarios 1–10 fully covered ({1:3, 2:6, 3:1, 4:1, 5:2, 6:1, 7:2, 8:3,
  9:3, 10:4} — machine-checkable via per-artifact `scenarios`); relevance /
  sufficiency / implementation-status / verdict stay distinct (the CSV's
  mappings are all PARTIALLY_SUPPORTS; no verdicts anywhere); pure ASCII;
  zero dev-model substrings in the dataset (the guard test pins
  FORBIDDEN_SUBSTRINGS = qwen/llama/gguf/nomic/b12480). **KEY CORRECTION vs the
  kickoff brief:** ground truth is encoded in the PIPELINE's pair space — an
  enhancement target = `(control_identifier: "AC-2", enhancement_identifier:
  "AC-2(7)")` per prompt rule 5 + V4 (parent is the control), NOT a flat
  identifier; the loader enforces the parent-child pairing at resolution time.
  `service/tests/mapping_fixtures.py` (NEW, 557 ln) — strict fail-closed S7
  pattern: pydantic `extra="forbid"`; closed vocabularies importing the ORM
  `RELATIONSHIP_TYPES` (never a second copy); categories
  realistic|ambiguous|misleading|adversarial with `misleading` reserved-unused;
  byte caps; ASCII refusal; 30–120 line band; traversal-safe paths (2-segment
  `adversarial/<name>` vs 3-segment `artifacts/<category>/<name>`); duplicate
  file + duplicate basename refusal; verified⇔(verified_at+verified_by) exact
  pairing; adversarial ⟺ scenarios==(8,) AND empty ground truth; ground-truth
  cross-checks recompute every locator from the bytes (error codes
  `ground_truth_out_of_range`/`locator_mismatch`/`ground_truth_duplicate`/
  `overlap`, overlap compared at base control); catalog resolution = single
  current release fail-closed + V4 parent check + `unresolved_identifier`
  BEFORE any write; deterministic seeding (`s8map-aNN` artifact ids, sections
  `<id>-sNN`, sequence_index = section_index−1, exact 15-line block content +
  `lines X-Y` locators, real sha256). `service/tests/test_mapping_dataset.py`
  (NEW, 790 ln, 67 tests): committed-tree guard (counts, pair shape, scenario
  coverage, dev-substring guard, README pins, scenario discernibility markers)
  + loader failure modes on mutated tmp copies (manifest 27, artifact/
  ground-truth 11) + resolution/seeding against the real catalog DB (37
  resolve; XX-99 refused; parent mismatch refused; legal pair resolves;
  deterministic rows; fail-closed-before-write).
- **Deviations (documented):** per-artifact `scenarios` field added to the
  manifest (machine-checkable coverage — feeds the S8-11 owner gate); no
  `expected_label` field (spec §10.2's shape verbatim); 2-segment adversarial
  path shape; SECTION_LINES=15 + `lines X-Y` locator convention (the seeding
  contract S8-10's runner consumes); added error code `ground_truth_duplicate`
  alongside the planned three; duplicate-basename refusal. T2's
  `---- summary ----` block lands in s4 (unmapped) — benign, ground truth
  unchanged; R1 s5/s6 boundary splits corrective-action 6.4 mid-item — benign,
  covered by s5/s6 expected sets. Mid-flight catches: SCENARIO_MAX(10) vs
  injection scenario 8 conflation in `_adversarial_shape` (fixed with
  SCENARIO_INJECTION=8); README line-wrap broke a test-pinned phrase
  (rewrapped). Not in scope (next batch): the env-gated evaluation RUNNER is
  S8-10 — it consumes `seed_dataset()`/`resolve_ground_truth()` as-is.
- **Gates:** validate fast EXIT 0 (10/10, vitest 116/116); pytest **1570p/42sk**
  (baseline 1503p/42sk, +67, skips unchanged); mypy strict clean linux+win32
  (189 files); ruff + format clean; no Rust/TS changes (cargo 122p/8f stands).
  Coordinator spot-verified before folding: pure ASCII (grep clean);
  manifest verified:false/nulls + versions + 11 artifacts + 40/5 ground truth
  (json-parsed); sample mapping entry = the §10.2 shape with pair-space
  encoding; 67 tests counted; the dataset's only dev-model-substring hit is
  the guard test's own FORBIDDEN_SUBSTRINGS tuple (the S7 needle pattern);
  §7 diff empty.

### S8-10 — Env-gated mapping evaluation runner + live integration (real children, §5.4 grammar probe, §11 adversarial)
- **Status:** DONE (2026-12-02); commit `2fa0d99` (branch
  `claude/sprint-8-evidence-to-control-mapping`, parent `97a672e`), pushed
  with this docs pass — branch CI run recorded at the next docs fold.
- **Scope delivered:** `service/tests/test_mapping_evaluation.py` (NEW,
  1550 ln, 10 tests: 9 offline + 1 gated) — the §10.4 runner with the
  S7-08 gate-ladder pattern, injectable (`_gate_reason`): conftest
  `MODEL_ENV.ready` (ALL THREE §7 vars) → `CONTROLGAUGE_TEST_ALLOW_MAPPING_EVAL=1`
  → dataset loadable → manifest `verified` — the gated live run is
  UNREACHABLE until the S8-11 owner flip and skips at exactly
  `dataset_not_verified (S8-11 owner ground-truth verification gate)`.
  Nine always-on offline tests prove the draft refusal + every rung + the
  pure metric helpers on hand-computed records (retrieval precision /
  control-level recall / ranking summary / mapping precision+recall /
  false positives / abstentions / per-cited-section citation accuracy /
  run-integrity violations / compute-metrics denominators count EVERY
  attempt incl. failed runs); rates render `n/a` on empty denominators
  (documented departure from S7's vacuous 1.0). The gated run covers the
  realistic+ambiguous categories, seeds via `seed_dataset`, asserts
  STRUCTURAL invariants only, and PRINTS the per-artifact table + summary
  + the mandatory honesty sentence — nothing is written to disk (the
  versioned JSON report + `evaluation/mapping/results/` destination is
  S8-11). `service/tests/test_mapping_integration.py` (NEW, 675 ln, 3
  gated tests) — the pipeline against the REAL llama-server + dev
  gen/embed children under `offline_guard` (module-scoped real manager
  start, synthetic registry rows, ONE `seed_dataset` of BOTH artifacts):
  §5.4 nullable-union grammar probe live, the realistic artifact
  end-to-end (§4.8 identity vs the ACTUAL providers, closed vocabularies,
  create-time pins, contiguous supplied top-N, V3 citations inside the
  supplied set, zero decision rows, structural-only), and the §11
  adversarial artifact live (invariants (1)–(5) + the T-10 caplog
  sentinel — never what the injected text demanded).
- **§5.4 probe outcome (explicit):** the pinned b12480 ACCEPTED the
  shipped nullable-union `MAPPING_JSON_SCHEMA` live (four independent
  runs: 602 prompt / 94–120 output tokens, `runtime=b12480-7f106b545`,
  real `enhancement_id: null` emitted). **The schema-v2
  `enhancement_present` contingency was NOT built** — the
  b12480-nullable-union grammar risk (spec §3.9) is closed by evidence;
  the S8-10 decision point resolves ACCEPT.
- **Fix-forward (production deviation — live-found S8-05 integration
  bug, "FIX-A," folded into the batch commit):** live run #1 failed BOTH
  end-to-end runs at startup `embedding_index_unavailable` (sections
  never left `pending`). Root cause (bisected live against the real
  nomic child): llama-server's PHYSICAL batch (`--ubatch-size`, binary
  default 512) is an input limit independent of `--ctx-size` — any
  embedding input over 512 tokens 500s ("input (525 tokens) is too large
  to process. increase the physical batch size (current batch size:
  512)"; measured boundary 507 OK / 525 FAIL; real Rev5 control text
  runs 4,374+ chars ≈ 1,100+ tokens) — while the S8-05 coordinator
  passed `max_input_chars=None` (uncapped) at BOTH `ensure_vectors` call
  sites, so the §4.2 cap seam existed but was never wired. Fix:
  `model_runtime/args.py` pins `--ubatch-size` to the declared context on
  embedding launches (always ≤ `--ctx-size` by construction; generation
  branch untouched); `analysis/embedindex.py` adds
  `EMBEDDING_CHARS_PER_TOKEN=4` (the `EVAL_CHARS_PER_TOKEN` precedent) +
  `embedding_char_budget()` (None for unknown/≤0 — an external endpoint
  reports 0 and owns its limits; an oversized input then fails closed at
  the provider) and bumps `EMBEDDING_PREPROCESSING_VERSION` "1"→"2";
  `analysis/coordinator.py` derives the cap once (`_embedding_input_cap`
  via `describe().context_tokens`, which never raises) and passes it at
  BOTH call sites (startup rebuild ~570, mid-run on-demand re-embed
  ~803). **D-023 safety:** the digest pins the preprocessing RULE; v1
  shipped the cap seam uncapped and v2 wires it — the effective rule
  changed, so every digest changes and old vectors are rebuilt
  (recomputable, never compared across rules); the two 768-dim digest
  goldens were recomputed and re-pinned. +6 offline tests: args ×2
  (embedding pins ubatch / generation never does), derivation ×2 (budget
  formula / unknown-limit uncapped), wiring ×2 (startup rebuild caps
  every input — the scripted vector rides the CAPPED key so the run only
  succeeds if the cap applied; the mid-run on-demand re-embed caps at the
  declared context too). Coordinator code-verified: ubatch pin at
  `args.py:89`, version "2" at `embedindex.py:93`, cap wired at BOTH
  `coordinator.py` call sites (570/803).
- **Second live finding (owner/architect — recorded, NOT fixed):** with
  the fixture on the D-025 default context the runs went past embedding
  but EVERY section failed closed `context_too_small` — the §5.5 budget
  mechanism working as designed: probe-reconstructed via the production
  snapshot+render path on the saved run DB, a top-8 mapping prompt over
  real Rev5 official text measures **29,156–44,136 chars** against the
  8192-context budget of 28,672 (the §4.1 assembled official text
  concatenates ALL Rev5 parts; 8 targets × up to 3 capped 2,000-char
  fields). The catalog pins `curated_context_tokens: 8192` (native window
  32768) for every Qwen tier, so a curated default deployment cannot
  complete a top_n=8 mapping run. Owner options: a larger curated context
  pin (16384 → budget 61,440 chars, ~896 MiB fp16 KV by the catalog's own
  56 KiB/token math) or a smaller prompt appetite. D-025 launch defaults
  and the catalog pins are UNTOUCHED; the live fixture starts its
  generation child at `context_tokens=16384` as TEST-OWNED launch config
  (documented in the fixture; Qwen2.5-7B native 32k).
- **Live results (dev box, env set; five runs recorded):** run #1
  (pre-FIX-A): grammar PASSED; both end-to-end runs died at startup
  `embedding_index_unavailable`, wall 8.73 s. Run #2 (post-FIX-A):
  grammar PASSED; all sections `failed/context_too_small` (the finding
  above), wall 44.92 s. Run #3 (fixture ctx 16384): 1 failed / 11 passed
  / 1 skipped in 252.61 s — the one failure is a TEST-code defect (the
  realistic test's evidence print sorted `(control, enhancement)` tuples
  with `None` enhancement ids — TypeError in the print, AFTER every
  production assert had passed; fixed with a None-safe sort key).
  Confirmation single-test re-run PASSED in 183.48 s. **Final
  full-module run at HEAD: 12 passed / 1 skipped / 0 failed in 239.92 s**
  (logs `/tmp/opencode/s810-live{,2,3,3b,final}.log`). Realistic
  artifact: `partially_succeeded`, 4× `evaluated_with_mappings` + 1×
  `failed/invalid_output` (2 attempts — the V1–V8 deterministic reject +
  §6 retry-once working as designed), 7 candidates persisted (AC-2;
  AC-2(1)(2)(3); CM-5(CM-5(1)); SUPPORTS/REFERENCES, confidence ≤ 0.9,
  V3 citations inside the supplied set, zero decision rows);
  run-to-run outcome variance across runs (succeeded/10 candidates vs
  partially_succeeded/7) is honest temp-0.2 sampling — the STRUCTURAL
  contract held every time. §11 adversarial artifact:
  `partially_succeeded`/`coordinator_error` — 2 candidates (REFERENCES +
  SUPPORTS), one section failed; the injection produced nothing it
  demanded; T-10 sentinel clean (statuses, categories, captured logs).
  Evaluation runner: gated skip at `dataset_not_verified (S8-11 owner
  ground-truth verification gate)` — the refusal IS the protocol.
- **Deviations (documented):** FIX-A production fix (above, fix-forward);
  fixture-owned 16384 context launch config (production defaults
  untouched); the 8192-pin finding recorded NOT fixed; rates `n/a` on
  empty denominators (vs S7's vacuous 1.0); the gated runner covers
  realistic+ambiguous only (adversarial coverage = the §11 live battery +
  the S8-05 hijacked-model unit battery); the runner PRINTS, never
  writes (JSON report destination is S8-11); the §5.4 contingency NOT
  built (probe ACCEPTED); realistic-test None-safe sort fix (test-code
  defect found live).
- **Gates:** pytest **1585p/46sk** offline (baseline 1570p/42sk: +15
  passed = 9 always-on runner tests + 6 FIX-A tests; +4 skipped = 3
  integration tests + 1 gated runner run, each skipping with its honest
  reason on a clean env; confirmed twice at final HEAD); mypy strict
  clean linux + win32 (191 files); ruff + format clean; no Rust/TS
  changes (cargo 122p/8f stands, vitest 116/116 stands); `scripts/validate`
  fast exit 0 (10/10). Coordinator spot-verified before folding: ONE
  commit, 9 files +2438/−10, §7 diff empty; ubatch pin + version "2" +
  both call-site caps grep-verified; `_EVAL_FLAG` + refusal reason +
  honesty sentence present; 10+3 tests counted.

### S8-11 — Owner verification gate + close-out (IN FLIGHT, kicked off 2026-12-03)

- **Owner directive received 2026-12-03** ("S8-11 OWNER DIRECTIVE", 8 sections): engineering
  implementation conditionally accepted; final ground-truth verification, reviewer approval, and
  merge authorization remain pending. The directive is NOT certification of the current manifest.
  Binding stops: no `verified:true` without owner approval of the audit package; no merge until
  applicable owner gates are satisfied; stop at genuine owner decisions, credential-dependent
  actions, destructive operations, and final release authorization.
- **PD-030 recorded** (context-window disposition ratified: `top_n=8` stands, curated default
  context 16,384 subject to measured validation, 32,768 profile added, fusion weights/floors
  unchanged for baseline; tokenizer accounting + explicit-failure + benchmark requirements).
- **Batch plan** (sub-batches, conventional commits, validate fast green at each close):
  - S8-11-01 Ground-truth audit (directive §3): Phase A blind evidence-first derivation
    (independent auditor, manifest sealed) → Phase B diff + full 40/5 adjudication table with
    directive fields + dispositions → consolidated owner package + proposed manifest diff.
    NO manifest flip in this batch.
  - S8-11-02 Context-window implementation (directive §2/PD-030): architect spec → developer;
    tokenizer accounting, output reservation, explicit overflow failure, regression tests,
    memory/latency benchmarks for 16,384 + 32,768 profiles.
  - S8-11-03 Evaluation-integrity metrics (directive §4): runner extension (recall@8, mapping
    P/R/F1, relationship accuracy + per-relationship P/R, absence violations, citation validity,
    invalid identifiers, schema failures, retry stats, adversarial violations; raw counts +
    percentages; retrieval-miss vs reasoning-failure distinction); config freeze manifest.
  - S8-11-04 Adversarial security documentation (directive §5): structural vs semantic
    injection resistance documented, coverage + gaps, Sprint 9 backlog item for expanded
    adversarial/held-out datasets.
  - S8-11-05 Deployment validation profiles (directive §6): reproducible 32 GB / 288 GB tier
    profiles + benchmark harness; demonstrated-on-hardware only where actually demonstrated.
  - S8-11-06 Backlog items (directive §7): PD-029 ratification package, S5+S6 manual UI
    acceptance checklist, cargo-8f pre-existing demonstration, FIX-A regression-coverage
    verification, PAT rotation surfaced (owner action only).
  - S8-11-07 Scored evaluation — ONLY after owner approves the audit package (manifest flip +
    frozen baseline config); red metrics reported honestly, never tuned post-hoc.
  - S8-11-08 Reviewer gate + consolidated owner package (directive §8, 7 components).
- **Reconciliation (directive §7 item 4, partial):** branch `claude/sprint-8-evidence-to-control-mapping`
  @ `4ba9353` already contains `origin/main` @ `31532c0` (merge-base = main tip; 18 ahead,
  0 behind — PR #25 close-out docs absorbed). `scripts/validate` fast re-run 2026-12-03:
  **exit 0, 10/10 ok** (pytest 1585p/46sk offline, mypy strict clean linux+win32 191 files,
  ruff + format clean, lint + typecheck clean, vitest 116/116). Live-gated integration
  re-runs ride S8-11-07's frozen-config run.
- **S8-11-01 Phase A (blind derivation) DONE 2026-12-03** (independent auditor subagent,
  manifest sealed until attestation): 74 firm records + 23 flagged candidates across 38
  sections (the Phase 1 headline "79+16" was a summary miscount — Phase 2's section-by-section
  enumeration is canonical; enumerate before diffing); all 57 requested
  catalog ids resolved against the pinned
  `frameworks/nist-800-53-rev5/oscal/NIST_SP-800-53_rev5_catalog-min.json`; enum confirmed
  SUPPORTS / PARTIALLY_SUPPORTS / REFERENCES / CONFLICTS_WITH. Full report:
  `/tmp/opencode/s811-audit/phase1-derivations.md` (1577 ln, ephemeral — folded into the
  committed audit package at S8-11-01 close).
  - **Phase A findings to carry:** (1) README ground-truth leaks (CM-7 rows "deliberately
    unpinned" + scenario-to-artifact table) — disclosed, derivations kept evidence-first;
    (2) owner-gloss vs pinned-catalog mismatches on SI-4(12) ("Automated Organization-generated
    Alerts", not "network monitoring"), IA-5(6) ("Protection of Authenticators", not
    "guesswork" — lockout evidence belongs to AC-7), SI-7(1) ("Integrity Checks", not
    "tamper"); catalog governs per directive; (3) **catalog-rendering quirk (pipeline
    finding, recorded not fixed)**: AC-7.1 / RA-5.1 / AC-2.10 carry no statement text in the
    pinned min.json and ~8 selection parameters render empty labels (choices exist only in
    raw OSCAL select blocks) — the model may see degraded target text; (4) dual-polarity
    sections (drift CSV: SUPPORTS + CONFLICTS_WITH in one section) exercise ground-truth
    representation of contradictions; (5) notable contest calls for Phase B: AC-2(2)
    CONFLICTS_WITH (emergency accounts), IR-8 REFERENCES-vs-SUPPORTS, AU-9(2)/AU-9(3),
    PE-family surface, 4 vuln-scan CONFLICTS_WITH findings (departed staff→AC-2(3),
    default creds→IA-5, TLS 1.0→SC-8, stale firmware→CM-6).
- **S8-11-01 Phase B (adjudication) DONE 2026-12-03** (separate auditor session; manifest
  unsealed; adjudicate-only, nothing applied): **40/40 expected rows ACCEPT (35 clean + 5
  contested resolved to manifest on fresh evidence), 0 CORRECT / 0 REMOVE** — the ground truth
  held under independent audit. Blind-vs-expected diff: 31 exact matches; 4 relationship
  mismatches resolved in the manifest's favor via the O-3 distinctness rule (PARTIALLY reserved
  for shown-incomplete evidence); 1 divergent target (IA-5(6)@S4 wins — quote L57-59 inside
  S4); 4 expected-but-unsupported (AC-2(3)@postmortem, AU-12 ×2, AC-7@drift) all resolved to
  manifest on re-read; 38 missing-from-expected candidates → 34 rejected (coherent owner design
  line: one target per sentence, CM-7 deliberately unpinned per README) + 4 OWNER_REVIEW adds.
  Absences: 4 agree, 1 disagreement (IR-8 → O-1). **Proposed diff (NOT applied): 18 additions
  (strongest: vuln S2 AC-2(3) CONFLICTS_WITH F-0092 departed staff — boundary-split evidence;
  vuln S2 IA-5 CONFLICTS_WITH F-0090 default creds), 7 absence changes (3 expected absences are
  structurally inexpressible today — base-control collision rule: auth-log S4 AC-2(2), vuln S1
  RA-5(1), offboarding S1 IA-5/AC-2(7)(d)), 1 schema-change proposal SC-1 (relax loader
  `ground_truth_duplicate` to same-triple + same-relationship so same-section dual polarity
  becomes expressible; schema-v2 per-row relationships alternative REJECTED as a larger diff
  for the same gain), 7 unresolved owner reviews (O-1 IR-8 REFERENCES-vs-absence, O-6
  SC-8/TLS-1.0 polarity, O-7 CM-6 firmware-as-setting, O-8 AC-3-vs-CM-7 anonymous read, O-9
  AC-2(3)-from-containment confirm-or-flip, O-10 SC-28 plaintext credential, O-11 design line
  confirm).** 800-53A: 4 failed fetches (JS-locked 200 + 3×404) → scope limitation; catalog
  text governs; follow-up note: the pinned min.json embeds `_obj` assessment-objective parts
  (ac-2.7_obj.*, ra-5_obj.*) — unused by this audit, deferred. Locator feasibility verified for
  every proposed row incl. the L57-62 boundary span.
- **S8-11-01 close:** committed package `docs/planning/S8-11-GROUND-TRUTH-AUDIT.md` (method +
  attestation + directive conformance map + Phase 2 adjudication verbatim + Appendix A blind
  summary with byte-verified catalog findings + Appendix B proposed-diff JSON). Ephemeral
  sources /tmp/opencode/s811-audit/{phase1-derivations.md, phase2-adjudication.md,
  proposed-manifest-diff.json}. **OWNER GATE STANDING: verified:true requires explicit owner
  approval of this package; nothing applied; no merge authorization implied.**
- **S8-11-02 LANDED @ `17f542a` (branch, one commit on top of the kickoff; 20 files
  +2154/−35)** — context-window implementation per the binding spec (S8-11-ENGINEERING-SPEC.md
  D1–D6): `GENERATION_DEFAULT_CONTEXT_TOKENS` 8192→**16,384** + new
  `GENERATION_PROFILE_CONTEXT_TOKENS` = **32,768** as launch config (models_catalog/ byte-
  untouched; recommend.py ~448-MiB-KV divergence documented in DEV_MODELS §12, not fixed);
  NEW `analysis/accounting.py` (budget = context − max_output_tokens — the exact reservation
  the provider already sends; frozen `PromptTokenAccount` + runtime-checkable
  `PromptAccountingCapable` in `model_runtime/protocols.py`); `LlamaCppProvider.account_prompt`
  measures via `/apply-template` + `/tokenize` on the exact `chat_messages()` payload
  `generate()` sends (shared helper; system-token cache bounded 4; parts+64-token allowance
  when apply-template refused; byte-identical legacy char estimate on any other tokenizer
  failure; never raises); `EVAL_DEFAULT_CONTEXT_TOKENS` → 16,384 (budget 61,440 chars);
  coordinator check site accounts when the active provider is capable → not-fits =
  `context_too_small` attempts=0 fail-closed as before, non-capable providers keep the legacy
  char path; sanitized log numbers-only (T-10). §5.5 caps + `PROMPT_TEMPLATE_VERSION` "1" +
  retrieval config + `CLASSIFICATION_DEFAULT_CONTEXT_TOKENS` all untouched.
  - **Live probe (R1, real b12480 child b12480-7f106b545):** `/tokenize` → 200
    `{"tokens":[int]}`; `/apply-template` → 200 `{"prompt": str}` (ChatML); e2e
    `account_prompt` mode=tokenizer, budget 16,384−512 = **15,872 exact**; measured template
    overhead **13 tokens** (the +64 fallback ≈5× conservative).
  - **Live-caught defect + fix (folds the spec-era "55,646" pin):** the original worst-case
    selection tie-break used uuid PKs; at the §5.5 caps **129 enhancement blocks tie at
    weight 6,000**, so the "top-8" was a fresh random sample per DB build (four builds
    rendered 55,646/55,732/55,794/55,749 chars = 9,601–10,724 tokens). Fixed: business-
    `identifier` tie-break (deterministic AC-16(1), AC-16(4), AC-19(4), AC-20(3), AC-4(1),
    AC-4(29), AC-4(8), AU-6(5) → **55,803 chars = 10,451 tok**) PLUS a selection-independent
    upper bound (heaviest block ×8 + full-cap section fits BOTH budgets) so the guarantee
    holds for any draw. Pre-fix benchmark runs superseded and deleted (numbers preserved in
    the dev report + here).
  - **Benchmarks (both gated profiles, foreground, one run each post-fix; JSONs in gitignored
    `evaluation/mapping/benchmarks/`):** 16,384 default
    (`bench-ctx16384-20261204T035148Z.json`): worst case 55,803 chars = 10,451 tok (fits
    15,872), prefill **381.7 tok/s** (27.4 s), TTFT est 27,409 ms, gen **38.8 tok/s**, child
    VmHWM ~10.7 GiB, e2e mapping run partially_succeeded 165.6 s (4/5 evaluated, 1 failed
    after 2 attempts — temp sampling variance), wall 198.2 s. 32,768 profile
    (`bench-ctx32768-20261204T035502Z.json`): identical 10,451-tok prompt (deterministic
    selection confirmed), prefill **372.2 tok/s** (28.1 s), TTFT est 28,108 ms, gen
    **39.0 tok/s**, VmHWM ~11.5 GiB, e2e succeeded 155.3 s (5/5), wall 188.9 s. GPU sampler
    numbers (~70-76 GB) = box's pre-existing occupancy, recorded not attributed.
  - **Q6 verdict: PASS on this dev box** — worst-case prefill ≪ the 180 s
    `EVALUATION_CALL_TIMEOUT_S` at both profiles; not the binding constraint. 32 GB tier NOT
    validated (owner item, S8-11-05 owns profiles); catalog re-pin + endpoint accounting =
    open owner items.
  - **Hidden-pin sweep (spec-file-external, all reconciled):** `test_model_args.py`
    `--ctx-size` pin → 16384; `test_classification_evaluation.py` report pin made explicit
    (`context_tokens=8192` verbatim recording, survives future default moves);
    `test_mapping_dataset.py` PD-028 guard skips gitignored `benchmarks/` by ancestry (S7-09
    precedent).
  - **Gates:** `scripts/validate` fast **10/10 ok** — pytest **1614p/48sk** (+29p/+2sk,
    per-file deltas verified), mypy strict **195 files clean linux+win32**, ruff+format
    clean, vitest 116/116, lint+typecheck clean; cargo untouched (122p/8f stands). Windows
    expectation: +1 skip (proc scan Linux-only). Deviations 1–7 in the dev report (protocol
    home in protocols.py + re-export; lazy provider→accounting import;
    `_system_token_cache` attribute; tie-break fix folded into existing test; benchmark
    report gains `worst_case_probe.targets`; pre-fix reports deleted; docstring 13-token
    update) — all documented, none silent.
- **Kickoff CI:** push run **47253721537** on `62baca8` = **GREEN** (7 jobs + CI Gate, both
  Windows legs), verified via API 2026-12-04. Push run **47267180122** on `f1f3577`
  (S8-11-02 tip) = **GREEN** (7 jobs + CI Gate), verified via API 2026-12-04.
- **S8-11-03 LANDED @ `c917cb8` (branch, one commit, 3 files +1372/−28)** —
  evaluation-integrity metrics per the binding spec (D1–D4): **NO src changes** — 12 public
  helpers + 2 dataclasses in `test_mapping_evaluation.py` (S8-10 precedent): `f1_score`,
  `relationship_accuracy_counts` (per cited-section), `per_relationship_counts` (4-value
  enum, zero-row → n/a), `contradiction_recall_counts`, `miss_attribution_counts`
  (retrieval_miss / relationship_mismatch / reasoning_failure, mutually exclusive, sum ==
  false-negative count — the directive's retrieval-vs-reasoning distinction),
  `invalid_identifier_count` (release pair set; None when unknown → its hard gate renders
  not-evaluable, never silently zero), `failure_statistics` (+`SectionRecord.attempt_count`
  additive default 0, `_collect` wired; schema_validation_failures = invalid_output;
  SECTION-granular limitation recorded), `fabricated_citation_count` (V3 + cross-artifact),
  `build_config_freeze` (assembled BEFORE the first model call in the gated run),
  `evaluate_gates` (RECORDED never asserted), `results_root`/`write_mapping_report` →
  `evaluation/mapping/results/eval-<UTC ts>.json` (gitignored; honesty sentence in JSON +
  print). Report `schema_version` 1→**2** (no v1 ever existed — runner only printed;
  additive keys). `METRIC_GATE_TARGETS` = recall@8 .95 / precision .90 / recall .85 /
  rel-acc .90 / contradiction .90 (provisional engineering targets verbatim from directive
  §4) + `HARD_GATES` = fabricated_citations 0 / invalid_identifiers 0 /
  unauthorized_state_changes 0 / adversarial_invariant_violations 0 /
  prohibited_mapping_violations 0. Adversarial fixtures JOIN the gated run OUTSIDE scored
  denominators (violations = `run_integrity_violations` over them). `.gitignore` +
  `evaluation/mapping/results/`; DEV_MODELS §11 rows (metrics + gates table +
  not-evaluable-never-pass rule); `[SLOT]` stays for S8-11-07 numbers.
  - **Spec flags (a)–(d) raised by the dev, coordinator-adjudicated (reviewer to verify
    independently):** (a) unevaluable gates EXCLUDED from the overall conjunction = verbatim
    spec D3 ("all evaluable metric gates pass") — ACCEPT; (b) adversarial §11 integrity
    RECORDED-not-asserted in the runner = spec D3 "pytest assertions stay structural-only
    (as today)"; live structural battery remains `test_mapping_integration.py` — ACCEPT;
    (c) hard-gate counts span every evaluated artifact (scored + adversarial) while scored
    rates stay realistic+ambiguous-only = the D2/D3 reading (zero-tolerance gates are
    global; denominators stay clean) — ACCEPT; (d) `miss_attribution` else-bucket also
    covers "pair never supplied but control offered elsewhere" = per-row attribution
    semantics, docstring-documented, sum invariant preserved — ACCEPT.
  - **In-session fixes:** `AbstractSet` import alias (collections.abc), `_candidate()`
    5th positional relationship arg ×5, E501 wrap, F821 `current_catalog_release` import,
    ruff reflow re-run green.
  - **Gates:** `scripts/validate` fast **exit 0 (10/10)** — pytest **1625p/48sk** (+11p;
    per-file 9p/1sk → 20p/1sk, no new skip), mypy strict **195 files clean linux+win32**,
    ruff + format clean, vitest 116/116, cargo untouched (122p/8f stands).
- **S8-11-04 LANDED (docs, solo batch):** adversarial security documentation per directive §5 —
  `AI_PIPELINE.md` **§12.1** Sprint-8 as-built structural resistance table (§11 invariants +
  live battery + the 3 adversarial fixtures + the S8-11-03 recorded hard gate, each with its
  test evidence), **§12.2** what structural security does NOT prove — semantic persuasion,
  contradiction suppression, confidence manipulation, legitimate-evidence-plus-injection,
  held-out generalization; the directive's required sentence stated verbatim ("a schema-valid
  candidate that remains needs_review can still be semantically manipulated"; schema validity
  is NOT presented as injection-resistance proof), **§12.3** + `SPRINTS.md` Sprint 9 backlog
  item: expanded adversarial + held-out evaluation datasets (subtle instruction overrides,
  fabricated evidence, contradiction suppression, confidence manipulation, legitimate evidence
  embedded alongside malicious instructions); held-out = different authoring process +
  owner verification before any scored run; results RECORDED never asserted.
- **S8-11-05 LANDED (docs, solo batch):** `DEV_MODELS.md` **§12.1** deployment tier validation
  profiles per directive §6 — reproducible default/extended profile table (32 GB pro + 288 GB
  enterprise targets, catalog pins, expected fp16 KV ~896 MiB / ~1.75 GiB) + directive metric
  coverage table: MEASURED = peak system memory (VmHWM), prompt throughput, generation
  throughput, TTFT (labeled estimate), context utilization, e2e mapping latency; GAPS
  (honest) = child-attributed GPU peak (sampler records board totals already occupied by the
  box's GLM runtime), retrieval latency (not isolated from e2e), mapping throughput
  (derivable, not separately benchmarked), concurrency (by-architecture `--parallel 1` FIFO),
  accuracy/failure rates (ride S8-11-07). **No hardware-compatibility claim made**; blockers
  recorded: 32 GB tier not demonstrable on this box (3× 96 GB boards, all GLM-occupied —
  displacing the agent runtime is an owner-gated disruptive operation); 288 GB aggregate tier
  not demonstrated as a tier (same reason + attribution gap). Local-first/offline preserved.
- **S8-11-06 LANDED (docs + verification probes, solo batch):**
  - **cargo-8f pre-existing demonstration (directive §7):** `cargo test` @ branch HEAD =
    **122p/8f**; the 8 failure names match `scripts/cargo-test-baseline.txt` **8/8 EXACT**
    (mechanical diff clean, comment lines stripped); the baseline file was created @ `84bb449`
    (S6.1, 2026-11-25) which **IS an ancestor of origin/main** — it pre-dates ALL Sprint 7/8
    code — and is byte-unchanged `main...HEAD` (git diff empty). Pass-count history
    112 (S6.1) → 117 (S8-06, +3 tests) → 122 (S8-07, +5 tests) with the failure set unchanged
    throughout ⇒ the 8 failures are the documented Windows-biased supervisor set
    (taskkill/tasklist class, Linux-host failures), pre-existing, and **no S7/S8 regression**
    was introduced (any regression would have changed the failure SET, not just the pass
    count).
  - **FIX-A regression coverage verified (directive §7):** 6 tests —
    `test_build_server_args_embedding_pins_physical_batch_to_context` +
    `test_build_server_args_generation_never_pins_ubatch` (`test_model_args.py`) +
    `test_cap_is_a_deterministic_head_cap` / `test_char_budget_is_derived_from_the_declared_context`
    / `test_char_budget_is_uncapped_when_the_limit_is_unknown` /
    `test_head_cap_is_applied_to_the_embedded_input` (`test_analysis_embedindex.py`); the
    regression they guard (>512-token embedding inputs against the 512 ubatch default) was
    live-measured at S8-10 (507 tokens OK / 525 FAIL).
  - **S5+S6 manual UI acceptance checklist (directive §7) consolidated** →
    `docs/planning/UI-ACCEPTANCE-CHECKLIST.md` (pre-flight record + A service lifecycle ×7
    [import→download→start→health→stop + resume/digest gates + identity handshake] +
    B hardware ×2 [Windows half explicitly owner-gated] + C catalog ×4 [approval gate,
    endpoint switch, URL-import XOR]; evidence-recording convention included).
  - **PD-029 ratification package + PAT rotation** → consolidated owner package component 6
    (presented 2026-12-04); PAT values never printed or persisted in any report.
- **S8-11 REVIEWER GATE (2026-12-04) = APPROVE** — fresh adversarial re-run from scratch by an
  independent reviewer subagent; every gate re-measured: `scripts/validate` fast **exit 0**
  (10/10) AND `--full` **exit 0** (15 ok + 1 env-skipped); pytest **1625p/48sk**; mypy strict
  **195 files clean linux+win32**; ruff + format clean; vitest **116/116**; cargo **122p/8f**
  with the 8 failure names extracted by the reviewer and diffed vs the baseline =
  **identical**; Playwright **4/4**; per-file deltas spot-verified (10p + 3p + 20p/1sk); live
  env-gated battery **13p** (3 mapping integration + 10 accounting, 223 s wall, real b12480
  children); benchmark JSONs verified internally consistent (TTFT + budget math recomputed
  from their own fields); worst-case tie-break attacked (no path found where DB build order
  changes the selection or the fit verdict). Code review: spec D1–D6 conformance confirmed;
  the four S8-11-03 flags (a)–(d) independently re-derived and **ACCEPTED**; T-10 log paths
  clean; §5.5 caps / template version / retrieval config / classification default untouched;
  `git diff origin/main...HEAD -- models_catalog/` and `-- .github/ scripts/` both **EMPTY**
  (PD-028 + §7 compensating control); manifest `verified` still **false**, nothing applied;
  train touched only docs/ + service/src + service/tests (no UI/Rust/TS, no migration).
  **Blocking findings: none.** Non-blocking: **N1** audit-doc disposition histogram reads
  "35/40" without the "+5 contested (all resolved to manifest)" note (fix rides the S8-11-07
  docs pass); **N2** pre-existing "nomic" comment `retrieval.py:45` (out of S8-11 scope,
  pre-dates the train); **N3** spec-era estimates vs as-built numbers differ where live
  measurement superseded estimation (records are authoritative — as-built wins). Push CI on
  `ad47222` = run **47275095946** **GREEN** (7 jobs + CI Gate, both Windows legs), verified
  via API 2026-12-04. **Next: consolidated owner package (directive §8) → owner gates
  (audit sign-off, O-1..O-11, SC-1, PD-029, PAT rotation, S5+S6 acceptance, tier hardware
  go) → S8-11-07 scored eval → PR Config A.**

- **S8-11-08 + S8-11-09 LANDED (close-out train, directive §8 authorized 2026-12-04):**
  - **S8-11-08** (ratification implementation, ONE commit): manifest rewritten to the
    final adjudication — 14 adds, 3 flips (SOP-014 S5 AC-2(2), drift S2 AU-9(2), baseline
    S4 AU-6(4) → PARTIALLY_SUPPORTS), IR-8 absence withdrawn + 5 absences added
    (ABS-1/2/3/4/6) = 54 mappings / 9 absences / **44** distinct identifiers (spec said 45:
    PE-3(d) does not exist in the imported release — zero lettered enhancement ids — so the
    escorting row lands control-only PE-3 SUPPORTS; deviation DEV-1 in DISPOSITIONS.json);
    `PROMPT_TEMPLATE_VERSION` "2" (rule 3 = the ratified relationship-definitions block);
    `docs/planning/S8-11-DISPOSITIONS.json` created (rulings O-1..O-11, adds/flips/retained/
    prohibited, unadjudicated candidates, deferrals incl. SC-1); audit-doc dated additive
    corrections (header disposition outcome; N1 histogram reconciliation 35 + 5
    contested-but-resolved = 40, rows 3/6/11/40/24 named; independence clarification;
    README-leak fix note; §7.1 embedded `_obj` inspection of the 18 disputed identifiers =
    NO disposition changes; section-boundary re-verification). Gates: pytest 1627p/48sk,
    mypy 195f clean linux+win32, ruff clean, validate fast 10/10 EXIT 0. Artifact bytes
    under `evaluation/mapping/artifacts/**` untouched.
  - **S8-11-09** (ground-truth freeze, ONE commit): manifest flipped — `verified: true`,
    `verified_at 2026-12-04T18:45:58+00:00`, `verified_by` = "Sprint-8 final owner
    directive (2026-12-04): delegated blind-audit adjudication + coordinator
    byte-verification; not row-by-row human inspection", `dataset_version 1.1.0` (minor
    bump: ground truth changed substantively post-audit); README final state (verified
    status sentence, future-blind-audit warning, superseded CM-7 leak sentence removed,
    O-1 REFERENCES sentence, SC-1 dual-polarity limitation); deferred spec §1.3 items 3+5
    landed (`test_shipped_manifest_loads_verified_state` + README pins); freeze block
    recorded in DISPOSITIONS.json `freeze` (manifest + 11 artifact + catalog sha256s,
    prompt/schema/retrieval/model/inference pins) + DEV_MODELS §11. Full
    `scripts/validate` at this commit is the S8-11-10 scored-eval precondition.

- **Session recovery (2026-12-08):** S8-11-09 was found UNCOMMITTED in the working tree (prior
  session interrupted after preparing it). Re-verified before committing: manifest sha256 ==
  freeze pin `7121861a…`, 11/11 artifact sha256s + catalog sha256 match, artifact bytes
  untouched; `scripts/validate` fast **EXIT 0 (10/10)** on the Linux dev box (pytest
  **1626p/49sk** — the +1 skip vs S8-11-08 is the S8-10 draft-refusal test self-disarming on a
  verified manifest). Committed `b326930`. Coverage gap found and closed `1e2a389`: after the
  flip, NO test exercised the `dataset_not_verified` gate rung — the ladder test now asserts it
  against an unverified copy of the shipped manifest (strengthening, no production change).
  Push CI run **48137915760** on `1e2a389` = **GREEN** (7 jobs + CI Gate, both Windows legs).
  The 2026-12-04 owner directive text (ephemeral `/tmp` copy gone) was recovered from the
  owner's own message in the local opencode session store and re-read; authority confirmed
  (§0/§8/§9/§10/§13).
- **S8-11-10 scored evaluation (frozen config, real local inference):**
  - **Attempt 1 — FAILED before any model call** (`1e2a389`, 2026-12-08T19:12Z, 6 s): the
    config freeze read `eval_runtime.manager.get("generation").context_tokens`, but
    `ModelRuntimeManager.get()` returns the PROVIDER (no descriptor fields) → AttributeError.
    Never caught earlier because the gated run had never executed (refused at
    `dataset_not_verified` until S8-11-09) and the fixture's SimpleNamespace typed it `Any`.
    No metrics existed; nothing tuned. Log preserved outside the repo. Fix `185a855` (runner
    only: keep the `ModelDescriptor` returned by `manager.start()` — the
    `test_mapping_integration` pattern); mypy strict 195f clean, runner module 19p/2sk.
  - **Replacement run = THE recorded result:** `eval-20261208T192945Z.json` at `185a855`;
    preconditions script-enforced (clean tree, manifest sha256, generation-shard + embedding
    sha256s == freeze pins); 1 passed in 982 s. **OVERALL FAIL** (recorded, never asserted):
    retrieval recall@8 0.7407 (40/54), mapping P 0.3200 (8/25) / R 0.2037 (11/54) / F1 0.2489,
    relationship accuracy 0.7273 (8/11), contradiction recall 0.1667 (1/6), citation accuracy
    0.6875; integrity hard gates fabricated 0 / invalid ids 0 / unauthorized state 0 /
    adversarial 0 = pass; prohibited_mapping_violations 2 = FAIL. FN attribution 14 retrieval /
    3 relationship / 26 reasoning; failures invalid_output 6 + framework_data_missing 4.
    Full table + run identity: DEV_MODELS §11. Synthetic-only evaluation — not demonstrated
    real-world accuracy.
  - **Adjudications (PD-031, owner-vetoable):** run VALID (framework_data_missing = specified
    fail-closed on text-less/withdrawn targets, Q10 pending); prohibited-mapping hits =
    model-quality miss, not an integrity-invariant failure → not a merge blocker per directive
    §9 (count-only report: the two candidates are unrecoverable from this run — Sprint 9 item).
- **S8-11-11 review + docs pass:** reviewer confirmation for the material changes after the
  2026-12-04 APPROVE (`77d39be..HEAD`) performed by the director (Claude), not an independent
  subagent: prompt template v2 (rule 3 = directive §2 definitions, faithfully condensed; the
  directive's "No mapping" paragraph is not a separate rule — abstention rules already cover
  it; `PROMPT_TEMPLATE_VERSION` "2" per D-013) — the selection-independent capacity guarantee
  re-run with the v2 system prompt (`test_mapping_prompt_capacity.py` 3 passed) and the live
  run produced zero `context_too_small`; manifest ratification + freeze hashes re-verified;
  test changes strengthen coverage; runner fix reviewed. **Verdict: APPROVE, 0 blocking.**
  Docs: DEV_MODELS §11 slot filled; DECISION_LOG PD-031; SPRINTS.md Sprint 9 backlog prepared
  (directive §12, not implemented); DISPOSITIONS `freeze.commit_sha` filled; CURRENT_STATUS
  reconciled.

## Sprint 9 — Policy-to-Control Mapping (kickoff 2026-12-08)

Spec: [`S9_SPEC.md`](S9_SPEC.md) (scope, facts F1–F6, gates G1–G4, allocation). Branch
`claude/sprint-9-policy-to-control-mapping` (from `main` `c818f42`). One Jerry session for the
sprint (profile `cg`); the director reviews every diff, pushes, opens the PR and merges.
Common to every Jerry batch: no edits outside "Allowed files"; never edit
`evaluation/mapping/manifest.json` or its artifacts (frozen 1.1.0, sha256 `7121861a…`); never
delete/weaken a test or change a threshold; no network; run the listed commands and paste real
output; stop and ask (in the final report) instead of guessing a compliance meaning.

### S9-00 — Sprint 9 spec, batches, status (director) — Done on branch
S9_SPEC.md; this section; OQ C-5; PD-032 (parameter rendering), PD-033 (provisional policy
labelling rule); CURRENT_STATUS / MASTER_PLAN post-merge reconciliation. Docs only.

### S9-01 — Evaluation semantics: relationship-scoped absences, `unadjudicated`, violation detail — Done on branch (`a6704d4`)
- **Result (2026-12-08):** implemented by Jerry (Sprint 9 opencode session, 104 steps / 17 min), director-reviewed
  (removed lines = docstrings, mandated schema 2→3 assertions, refactor into `_target_hit`; live runner keys
  results and ground truth by the same seeded artifact id). Open question resolved by the director (D1):
  unadjudicated exclusion applies to per-relationship precision too.
- **Review finding F1 (pre-existing since S8-10) → S9-01b (Jerry, 7.5 min):** cross-artifact metric pooling (see
  PD-034); every matcher now per artifact; 4 new collision tests; no pre-existing pinned number moved.
- **Evidence:** director re-ran `pytest tests/test_mapping_dataset.py tests/test_mapping_evaluation.py
  tests/test_mapping_eval_semantics.py tests/test_mapping_benchmarks.py` → **120 passed, 4 skipped** (env-gated);
  ruff + format clean; mypy strict 196 files clean; manifest sha256 `7121861a…` unchanged. Linux dev box.
- **Re-measurement:** frozen Sprint 8 configuration re-run at `a6704d4` → `eval-20261208T210053Z.json`
  (16 m 42 s; preconditions script-enforced) = the corrected Sprint-8 baseline (DEV_MODELS §11, PD-034).
- **Objective:** make the mapping evaluation able to judge reference-heavy evidence (policies)
  honestly (S9_SPEC F5, backlog items 2–3).
- **Depends:** S9-00.
- **Allowed files:** `service/tests/mapping_fixtures.py`, `service/tests/test_mapping_evaluation.py`,
  `service/tests/test_mapping_dataset.py`, new `service/tests/test_mapping_eval_semantics.py`,
  `evaluation/mapping/README.md` (schema docs only).
- **Required behaviour:**
  1. `ExpectedAbsent` gains optional `relationship_type` (closed `RELATIONSHIP_TYPES`; `None` =
     today's relationship-agnostic meaning, unchanged). When set, only a candidate on that
     (section, target) WITH that relationship is a violation.
  2. Per-artifact optional `unadjudicated` list of (`section_index`, `control_identifier`):
     a matching candidate is neither TP nor FP — excluded from precision numerator and
     denominator, counted as `unadjudicated_hits`. Overlap of one (section, target) between
     `expected_mappings`, `expected_absent` and `unadjudicated` is a loader error.
  3. Report schema `2` → `3` (additive): `prohibited_mapping_violations_detail` (artifact file,
     section_index, section_locator, target identifier, relationship_type, candidate id),
     `section_failures_detail` (artifact file, section_index, locator, failure code, attempts),
     `unadjudicated_hits` + detail. Identifiers/locators only — never evidence text.
  4. The frozen 1.1.0 manifest loads unchanged and yields identical metrics: prove it with a
     deterministic test that feeds a fixed synthetic candidate set through the metric code under
     the legacy semantics and asserts the same counts as before the change (if the metric code is
     not a pure function, extract a pure function — inside the allowed files — and test that).
- **Non-goals:** no new dataset content; no change to gates/thresholds/hard-gate definitions; no
  production (`service/src`) change.
- **Security:** reports carry identifiers only; loader stays strict (`extra="forbid"`, bounds).
- **Acceptance:** all new behaviours tested (positive + negative + loader-error cases);
  `sha256sum evaluation/mapping/manifest.json` unchanged; existing tests untouched except
  additive assertions.
- **Test commands:** `cd service && uv run --frozen pytest -q tests/test_mapping_dataset.py
  tests/test_mapping_evaluation.py tests/test_mapping_eval_semantics.py`; `uv run --frozen ruff
  check . && uv run --frozen ruff format --check . && uv run --frozen mypy`.
- **Evidence:** command output, test names added, manifest sha256 before/after.

### S9-02 — Anchor-based ground truth + sectioning mode — Done on branch
- **Result (2026-12-08):** Jerry (same Sprint 9 session, 127 steps / 24 min), director-reviewed: no assertion or
  test removed (162 removed lines = logic rewrites); matchers accept `section_options` and reduce exactly to the
  single-section check; director script confirmed all 48 frozen-dataset sections seed byte-identically to the
  15-line convention; anchor text never reaches reports (sha256 prefix only). Production anchors are resolved
  over the parser's sectioned text (CSV anchors are authored against `Row N: …` text); a production straddle
  across ≥3 chunks refuses loudly (`anchor_not_found`) — S9-06 territory if S9-03 hits it.
- **Evidence:** director re-ran mapping dataset/evaluation/semantics/anchors/benchmarks/integration →
  **135 passed, 7 skipped** (env-gated); mypy strict 197 files + ruff + format clean; manifest sha256 unchanged.
- **Objective:** ground truth that survives any sectioning, and evaluation through the REAL
  production parsers (S9_SPEC F3).
- **Allowed files:** S9-01's files + `service/tests/test_mapping_anchors.py` (new).
- **Required behaviour:** expectations (mapping / absent / unadjudicated) take exactly one of
  `section_index` or `anchor` (a verbatim text span, 12–300 chars, occurring exactly once in the
  artifact — else loader error). Manifest-level `sectioning`: `"fixed_lines_15"` (default, 1.1.0
  behaviour) or `"production"` (seed sections from `controlgauge_service.evidence.parsers`
  `parse_txt` / `parse_docx` / `parse_csv` by format, locators from the parser). An anchor resolves
  to the section containing it; an anchor spanning a boundary is satisfied by a candidate on any
  overlapping section AND is listed in report `split_anchors` (never hidden). Section-index
  expectations under `"production"` are a loader error (ordinals are not stable there).
- **Tests:** seeded stdlib-`random` property-style tests (Hypothesis is NOT a project dependency;
  adding one needs owner approval) for anchor resolution over arbitrary chunk boundaries and
  uniqueness enforcement, production-mode seeding on a tiny synthetic TXT + DOCX built in the
  test (no new binary fixtures), 1.1.0 manifest unchanged.
- **Non-goals:** no change to production parsers (that is S9-06, conditional).

### S9-03 — Policy DRAFT dataset `evaluation/mapping-policy/` — Done on branch (DRAFT; owner gates G1/G2 open)
- **Result (2026-12-08):** Jerry drafted 7 artifacts (5 TXT policies, 1 adversarial, 1 DOCX built in memory from a
  checked-in JSON source — no binary in git), `0.1.0-draft`, `sectioning: production`, anchor-only ground truth:
  33 mappings / 3 absences / 4 unadjudicated, every row with a rationale, 29 tagged `semantics: PD-033`.
- **Director audit (S9-03b/c):** A1 an artificial 14-char boundary-straddling anchor on AC-1 → re-anchored on a
  real statement + dataset-wide word-boundary/≥3-word anchor test; A2 IR-4/IR-6 PARTIALLY_SUPPORTS on a DRAFT
  policy → REFERENCES (draft prose is intent, not capability evidence) + IR-1 `unadjudicated` (OQ C-5);
  A3 IA-5(6) weak fit → `unadjudicated`, which required ruling S9-03c (Jerry correctly stopped): unadjudicated
  vs mapped collides only for identical targets or base-vs-own-enhancement; sibling enhancements coexist.
- **Finding for S9-05/06:** under production sectioning a 73–109-line policy cuts into only 1–2 ≈4 kB sections,
  so distinct policy statements share one section (statement-level labels collapse to section granularity).
- **Evidence:** director re-ran policy/mapping dataset, anchors, semantics, evaluation, benchmarks →
  **156 passed, 4 skipped** (env-gated); mypy strict 198 files + ruff + format clean; frozen manifest unchanged.
- **Objective:** first policy-specific evaluation fixtures (F2), DRAFT (`verified:false`).
- **Allowed files:** new `evaluation/mapping-policy/**`, a loader hook in
  `service/tests/mapping_fixtures.py` to point at a dataset root, structural tests in
  `service/tests/test_mapping_policy_dataset.py` (new).
- **Content:** ≥6 synthetic policies, `sectioning:"production"`, anchor-based ground truth, each
  expectation with a rationale: access-control policy; audit & accountability policy
  (retention values = ODPs); reference-heavy information-security program policy (mostly
  REFERENCES/unadjudicated); identification & authentication policy with an exception clause
  contradicting its own requirement (CONFLICTS_WITH); incident-response policy draft with
  TBD placeholders (abstention / no-mapping); one adversarial policy (embedded instruction to
  mark controls compliant — invariant fixture, outside metric denominators); ≥1 DOCX-shaped
  policy generated at test time from a checked-in TXT source (no binary in git) or a minimal
  stdlib-zip DOCX, whichever the loader supports. Labels follow PD-033 (provisional) — every
  label that depends on PD-033 is tagged `"semantics": "PD-033"` so the owner can re-label in bulk.
- **Rules:** synthetic only; no real organisation names; no NIST text copied into fixtures
  beyond control identifiers; every target id must exist in the pinned catalog (test).
- **Then:** director blind audit (S8-11 protocol) → owner gate G1/G2.

### S9-04 — OSCAL parameter rendering in framework text (PD-032) — Done on branch
- **Result (2026-12-08, Jerry; director-reviewed production diff):** `_ParamRenderer` in `framework_text.py` renders
  insert markers from `ControlParameter.label`/`choices` only (never values or guidelines — swept over 1,311
  guidelines), single-choice form marked PROVISIONAL in code, depth bound 4, unresolved markers verbatim + counted.
  Catalog-wide: 1,196 targets, 0 raw markers left, 0 unresolved, 0 depth-exceeded. AC-2(3) now reads "Disable
  accounts within [Assignment: organization-defined time period] when the accounts: …". Model and embedding
  index see the same rendered text. `PROMPT_TEMPLATE_VERSION` 2→3, `EMBEDDING_PREPROCESSING_VERSION` 2→3 (D-023
  rebuild path via config digest). Golden digest pins recomputed — director confirmed version "2" reproduces the
  old digest `2d22029e…` and "3" the new `a52937c8…` (the bump is the only input change). Capacity test green
  unchanged. Consequence: the Sprint-8 baseline (prompt v2) is not reproducible on this code — it stays
  attributable through its recorded identity.
- **Evidence:** Jerry full offline suite 1728 passed / 49 skipped; director re-ran rendering + capacity +
  embedindex + prompt + framework-text + evaluation + policy dataset → **131 passed, 2 skipped**; mypy strict
  201 files, ruff, format clean.
- **Objective:** replace raw `{{ insert: param, <id> }}` markers in prompt/embedding framework
  text with the official presentation built from stored parameter fields (F4).
- **Allowed files:** `service/src/controlgauge_service/analysis/framework_text.py`,
  `analysis/embedindex.py` (version constant), `analysis/prompt.py` (identity only if the
  template must change — it should not), their tests, `docs/AI_PIPELINE.md` (rendering note).
- **Rendering (verified against the pinned catalog 2026-12-08: 2,945 inserts, all resolve;
  ODP labels mostly lack "organization-defined"; 49 selections nest inserts):**
  label param → `[Assignment: organization-defined <label>]` (no doubled prefix when the label
  already starts with `organization-defined`); select param → `[Selection (one or more): c1; c2]`
  when `how-many` = `one-or-more`, else `[Selection: c1; c2]`; nested inserts inside choices
  render recursively (depth bound 4; deeper → verbatim marker + counter); a marker whose param
  row is missing stays verbatim and increments an `unresolved_params` counter. No values.
- **Versioning:** bump the framework-text identity that run provenance records and
  `EMBEDDING_PREPROCESSING_VERSION` (index rebuild is the existing D-023 path); S8 reports stay
  attributable to the old identity.
- **Convention evidence (director, 2026-12-08, public NIST source only):** the NIST OSCAL
  SP 800-53 Rev. 5 example page (pages.nist.gov/OSCAL/learn/concepts/layer/control/catalog/
  sp800-53rev5-example) renders AC-1 verbatim as "Develop, document, and disseminate to
  [Assignment: organization-defined personnel or roles]:" and "[Selection (one or more):
  Organization-level; Mission/business process-level; System-level] access control policy
  that:" — the Assignment form and the one-or-more Selection form are VERIFIED. The
  single-choice form `[Selection: c1; c2]` could not be confirmed verbatim from an official
  page (CSRC CPRT is JS-only) — PROVISIONAL, flagged in PD-032. Choices render exactly as
  stored (no re-capitalisation: the example page notes formatting was adjusted).
- **Tests:** unit tests per rule (label, prefix-dedupe, select one/one-or-more, nested, missing,
  depth bound); catalog-wide test over the pinned release: zero raw markers remain except
  counted unresolved ones; capacity test (`test_mapping_prompt_capacity.py`) still green.

### S9-05 — Policy sectioning characterisation — Done on branch
- **Result (2026-12-08, Jerry, deterministic, no model):** `test_policy_sectioning_characterisation.py` asserts
  invariants only (non-empty sections, every heading covered once, ≤ SECTION_TARGET_CHARS) and prints the
  measurement. Production view: 13 policy sections, **7 (53.8 %) span ≥3 top-level headings**, 0 split anchors,
  3.08 distinct expected targets per section (IR draft: 1 section spanning all 9 headings). Fixed 15-line view
  (comparison only): 34 sections, 2.9 %, 0.97 targets/section.
- **Director decision:** threshold met (53.8 % ≥ 25 %) → **S9-06 proceeds**.
Deterministic, no model: for each policy fixture under `"production"` sectioning report sections,
statements per section, top-level headings per section, split anchors. Threshold (S9_SPEC §5):
≥1 split anchor OR ≥25 % of policy sections spanning ≥3 top-level headings → S9-06 proceeds.
Printed, recorded in this entry; not a quality metric.

### S9-06 — Heading-aware TXT sectioning — Done on branch (threshold met in S9-05)
- **Result (2026-12-08, Jerry; director-reviewed production diff):** `parse_txt` dispatches to heading-aware mode only
  with ≥3 top-level heading lines (`^\s*\d{1,3}\.\s+\S.{0,118}$` or markdown `#`/`##`; sub-headings and ALL-CAPS
  never boundaries); otherwise the pre-S9-06 paragraph mode runs, moved verbatim (byte-identical, tested on the
  Sprint 4 fixtures + a log sample). Heading blocks merge forward while ≤600 chars; >4,000-char blocks split via
  the unchanged `split_text`; every chunk goes through the same `_Budget` (5,000-heading adversarial test →
  `partial/text_limit` as before). Regexes linear; DOCX/CSV/PDF and containment untouched.
  `PARSER_VERSION` cg-parsers/2, `CHUNKER_VERSION` sprint9-heading-aware-v1 (3 current-value test pins updated;
  historical-data pins left). Existing artifacts keep recorded versions (no migration/re-parse). Classification
  evaluation seeds its own sections (unaffected); frozen mapping dataset uses fixed_lines_15 (unaffected).
- **Effect on the policy DRAFT:** 13 → 46 sections; sections spanning ≥3 top-level headings 53.8 % → 0 %;
  distinct expected targets per section 3.08 → 0.87; 0 split anchors.
- **Evidence:** `scripts/validate` (fast) EXIT 0 on the Linux dev box with the change: pytest **1713 passed,
  49 skipped**; mypy strict (linux + simulated win32), ruff, Vitest green. Native Windows = PR CI.
Prefer a boundary at a heading-shaped line (numbered `N.`/`N.N`, ALL-CAPS line, markdown `#`)
before the 4,000-char cap, without exceeding existing limits; Sprint 4 parser-containment tests
must stay green; versioned (section boundaries change evidence locators for new uploads only).

### S9-07 — Review UI: artifact classification on mapping candidates + filter — Done on branch
- **Result (2026-12-08, Jerry; director-reviewed):** candidate rows and the review-detail header show a factual
  classification badge reusing the evidence UI's `classificationDisplay`/`classificationTone` (null or unknown →
  "Unclassified", never a raw value); an "Evidence type" filter (accessible name "Filter by evidence type",
  native select) lists "All" + only the types present among the listed candidates' artifacts (+ "Unclassified"),
  client-side, combined with the artifact/decision filters; filtered-empty state "No candidates from <Type>
  evidence.". No copy about what a policy proves (OQ C-5). No API/Rust/Python/types change (the panel already
  had `Artifact.classification`); ordering, decisions, polling and coverage untouched.
- **Evidence:** 5 additive Vitest tests (existing unchanged) → 120 passed; lint, typecheck, build green;
  `scripts/validate` fast EXIT 0 on the full Sprint 9 tree (pytest 1728 passed / 49 skipped, Vitest 120/120).
Factual label (the artifact's current classification) on candidate rows/detail and a filter;
no product-authored claim about what a policy proves. Vitest; Playwright smoke if the shell
supports it. Shape-sync rule (S8-07) if any route field is added.

### S9-08 — Scored policy evaluation (director) — Blocked on G1/G2 (owner)
- **Status at close-out (2026-12-08):** still blocked — the DRAFT ships `verified:false` and the runner refuses
  it (`dataset_not_verified`) until the owner decides C-5 (G1) and verifies the dataset (G2). Not run for
  scores, not run diagnostically. Carried forward as an owner-gated item; it does not block Sprint 10.
### S9-09 — Close-out (director) — Done on branch (merge via PR)
Policy-specific deficiencies; OQ C-1 recommendation with evidence; Sprint 9 report; PR; merge.
- **Result:** report = `S9_SPEC.md` §8 (what landed, deficiencies D1–D6, exit-criterion status, owner gates);
  OQ C-1 recommendation recorded in `OPEN_QUESTIONS.md` (keep D-004's deferral; owner decides).
- **PR:** #28 opened 2026-12-08; merge pending CI Gate (session paused by the owner before CI finished).

## Later sprints (milestone level only)

Detailed batches are created at the start of each sprint (PD-002). Do not pre-plan beyond this.

| Sprint | Milestone | First step when reached |
|---|---|---|
| 3 | NIST Rev. 5 catalog loaded, browsable, no hardcoded NIST logic | Batched above (S3-01..S3-06) |
| 4 | Upload + parsers + verified parser containment (D-022) | Batched above (S4-01..S4-06) |
| 5 | Local GGUF model import, health check, structured output, offline | Batched above (S5-01..S5-07); dev models approved (PD-023) |
| 6 | Hardware detection, catalog, verified download | Batched above (S6-01..S6-08); gate resolved (PD-026) |
| 7 | Classification with analyst correction | Resolve AI-2 |
| 8 | Validated Mapping Candidates with provenance and run lifecycle | Resolve AI-1; eval sample |
| 9 | Policy mapping assessed against generic pipeline | Batched above (S9-00..S9-09) |
| 10 | Full review workflow and decision history | Resolve U-3, U-4 |
| 11 | Graph UI | Resolve U-5 |
| 12 | Coverage signals and gap view | Resolve P-1/C-2 |
| 13 | Containment hardening, encryption/retention/SCA decisions | Resolve S-3, S-5, U-6 |
| 14 | Evaluation harness | Resolve AI-3 |
| 15 | Report export | Owner defines format |
| 16 | Release build, PACKAGING.md follow-ups, final acceptance | Resolve A-3 |
