"""S9-01: the evaluation-semantics batch -- relationship-scoped
expected absences, the per-artifact ``unadjudicated`` disposition, the
schema-v3 report detail rows, and the legacy-equivalence proof.

The batch's honesty requirement: the frozen 1.1.0 manifest loads
unchanged and the metrics recompute IDENTICALLY from the same inputs.
The legacy-equivalence test below pins a fixed synthetic scenario's
exact counts; those numbers were derived under the PRE-change semantics
and cross-checked mechanically against the git-HEAD module (every
helper and every shared ``compute_metrics`` key identical; the only new
keys are the mandated additive ``mapping_precision_scored`` and
``unadjudicated_hits``). The metric code lives in
``test_mapping_evaluation.py`` as pure functions precisely so this file
can exercise it without a database or a model.

Loader tests mutate a COPY of the shipped tree (the
``test_mapping_dataset.py`` discipline): every refusal is exercised
against realistic data; the frozen tree itself is never touched.
"""

from __future__ import annotations

import copy
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from controlgauge_service.db import Database, initialize_database
from controlgauge_service.model_runtime.config import GenerationServerConfig
from tests.test_mapping_evaluation import (
    ArtifactResult,
    ExpectedAbsent,
    ExpectedMapping,
    GroundTruth,
    ProducedCandidate,
    SectionRecord,
    SuppliedEntry,
    Unadjudicated,
    _ground_truth_for,
    _rate,
    _report_manifest,
    build_report,
    compute_metrics,
    fabricated_citation_count,
    false_positive_count,
    format_report,
    mapping_precision_counts,
    per_relationship_counts,
    prohibited_violation_detail,
    section_failure_detail,
    unadjudicated_detail,
    unadjudicated_hit_count,
    write_mapping_report,
)

from .conftest import SeedDataDir
from .mapping_fixtures import (
    MANIFEST_FILENAME,
    MappingDatasetError,
    SeededArtifact,
    SeededDataset,
    dataset_root,
    load_artifacts,
    load_manifest,
    resolve_ground_truth,
)
from .mapping_fixtures import (
    DatasetArtifact as LoaderArtifact,
)
from .mapping_fixtures import (
    ExpectedAbsent as LoaderAbsent,
)
from .mapping_fixtures import (
    Unadjudicated as LoaderUnadjudicated,
)

P1 = "artifacts/realistic/account-provisioning-procedure.txt"
SYNTHETIC_FILE = "artifacts/realistic/synthetic.txt"

HONESTY_SENTENCE = "Synthetic-only evaluation -- not demonstrated real-world accuracy."


# --- the fixed synthetic scenario (legacy-shaped; locators included) ---


def _candidate(
    candidate_id: str,
    sections: tuple[int, ...],
    control: str,
    enhancement: str | None,
    relationship: str,
    run_id: str = "run-1",
) -> ProducedCandidate:
    return ProducedCandidate(
        candidate_id=candidate_id,
        section_indices=sections,
        control_identifier=control,
        enhancement_identifier=enhancement,
        relationship_type=relationship,
        confidence=0.9,
        source="ai",
        analysis_run_id=run_id,
        retrieval_method="hybrid",
    )


def _scenario() -> tuple[dict[str, ArtifactResult], dict[str, GroundTruth], dict[str, str]]:
    """The fixed legacy-shaped scenario, integrity-clean (the runner's
    V3/evidence rules hold: every cited section exists and supplies the
    candidate's pair). Deliberately the SAME shape as the hand-computed
    records the S8-11-03 tests pin, extended with locators and the one
    extra supplied entry that keeps candidate c4's citation honest."""
    supplied = (
        SuppliedEntry(2, 0, "AC-2", None),
        SuppliedEntry(2, 1, "AU-9", "AU-9(2)"),
        SuppliedEntry(3, 0, "AC-2", "AC-2(7)"),
        SuppliedEntry(3, 1, "IA-5", None),
        SuppliedEntry(4, 0, "CM-6", None),
        SuppliedEntry(4, 1, "AC-2", "AC-2(3)"),
        SuppliedEntry(5, 0, "AC-2", None),
    )
    sections = (
        SectionRecord(1, "no_candidates_retrieved", None, locator="lines 1-15"),
        SectionRecord(2, "evaluated_no_mappings", None, locator="lines 16-30"),
        SectionRecord(3, "evaluated_with_mappings", None, locator="lines 31-45"),
        SectionRecord(4, "failed", "invalid_output", locator="lines 46-60"),
        SectionRecord(5, "evaluated_no_mappings", None, locator="lines 61-75"),
    )
    candidates = (
        _candidate("c1", (2,), "AC-2", None, "SUPPORTS"),
        _candidate("c2", (5,), "AC-2", None, "SUPPORTS"),
        _candidate("c3", (3,), "AC-2", "AC-2(7)", "REFERENCES"),
        _candidate("c4", (4,), "AC-2", "AC-2(3)", "CONFLICTS_WITH"),
    )
    truth = GroundTruth(
        expected=(
            ExpectedMapping(2, "AC-2", None, "SUPPORTS"),
            ExpectedMapping(3, "AC-2", "AC-2(7)", "SUPPORTS"),
            ExpectedMapping(3, "IA-5", "IA-5(1)", "SUPPORTS"),
            ExpectedMapping(4, "AC-2", "AC-2(3)", "SUPPORTS"),
        ),
        absent=(
            ExpectedAbsent(5, "AC-2"),
            ExpectedAbsent(4, "AC-6(7)"),
        ),
    )
    results = {
        "art-1": ArtifactResult(
            artifact_id="art-1",
            run_id="run-1",
            run_status="succeeded",
            stop_reason=None,
            sections=sections,
            supplied=supplied,
            candidates=candidates,
            decision_rows=0,
        )
    }
    files = {"art-1": SYNTHETIC_FILE}
    return results, {"art-1": truth}, files


def test_legacy_semantics_unchanged_on_fixed_synthetic_records() -> None:
    """The S9-01 legacy-equivalence proof: the fixed scenario above, fed
    through the metric code, yields EXACTLY the counts the pre-change
    semantics produce. Every number below was hand-derived from the
    §10.4 definitions and mechanically cross-checked against the
    git-HEAD module (all 15 helpers and all 61 shared compute_metrics
    keys identical; the only new keys are the additive
    ``mapping_precision_scored`` / ``unadjudicated_hits``). With no
    unadjudicated rows and no relationship-scoped absences, S9-01 is
    invisible."""
    results, truth_by_artifact, _ = _scenario()
    metrics = compute_metrics(results, truth_by_artifact)
    assert metrics["artifacts_evaluated"] == 1
    assert metrics["sections"] == 5
    assert metrics["supplied_entries"] == 7
    assert metrics["produced_candidates"] == 4
    assert metrics["retrieval_precision"] == pytest.approx(3 / 7)
    assert metrics["retrieval_precision_hits"] == 3
    assert metrics["retrieval_recall"] == pytest.approx(1.0)
    assert metrics["retrieval_recall_hits"] == 4
    assert metrics["retrieval_recall_expected"] == 4
    # compute_metrics keeps the ranking as its dataclass; build_report
    # dictifies it (the report-shape test below pins that form).
    assert metrics["ranking"].sections_with_ground_truth == 3
    assert metrics["ranking"].sections_with_hit == 3
    assert metrics["ranking"].best_ranks == (1, 1, 2)
    # mapping precision: 1 matched of ALL 4 produced (no exclusions).
    assert metrics["mapping_precision"] == pytest.approx(0.25)
    assert metrics["mapping_precision_matched"] == 1
    assert metrics["mapping_precision_scored"] == 4
    assert metrics["mapping_recall"] == pytest.approx(0.25)
    assert metrics["mapping_recall_matched"] == 1
    assert metrics["mapping_recall_expected"] == 4
    assert metrics["mapping_f1"] == pytest.approx(0.25)
    assert metrics["false_positive_mappings"] == 1
    assert metrics["false_negative_mappings"] == 3
    assert metrics["unadjudicated_hits"] == 0
    assert metrics["relationship_accuracy"] == pytest.approx(1 / 3)
    assert metrics["relationship_accuracy_hits"] == 1
    assert metrics["relationship_accuracy_records"] == 3
    assert metrics["contradiction_recall"] is None
    assert metrics["contradiction_recall_matched"] == 0
    assert metrics["contradiction_recall_expected"] == 0
    per_relationship = metrics["per_relationship"]
    assert (
        per_relationship["SUPPORTS"]["precision_hits"],
        per_relationship["SUPPORTS"]["precision_candidates"],
        per_relationship["SUPPORTS"]["recall_hits"],
        per_relationship["SUPPORTS"]["recall_expected"],
    ) == (1, 2, 1, 4)
    assert (
        per_relationship["REFERENCES"]["precision_hits"],
        per_relationship["REFERENCES"]["precision_candidates"],
    ) == (0, 1)
    assert per_relationship["REFERENCES"]["recall"] is None
    assert per_relationship["PARTIALLY_SUPPORTS"] == {
        "precision": None,
        "precision_hits": 0,
        "precision_candidates": 0,
        "recall": None,
        "recall_hits": 0,
        "recall_expected": 0,
    }
    assert metrics["miss_attribution"] == {
        "retrieval_misses": 0,
        "relationship_mismatches": 2,
        "reasoning_failures": 1,
    }
    assert metrics["failure_statistics"] == {
        "total_attempts": 0,
        "sections_with_retry": 0,
        "failures_by_category": {"invalid_output": 1},
        "schema_validation_failures": 1,
        "granularity_note": (
            "retry statistics are section-granular (mapping persists a "
            "per-section attempt_count, not per-attempt rows)"
        ),
    }
    assert metrics["abstained_sections"] == 1
    assert metrics["sections_with_expected_mappings"] == 3
    assert metrics["citation_accuracy"] == pytest.approx(0.75)
    assert metrics["citation_accuracy_hits"] == 3
    # The integrity invariants hold on this scenario (the hard-gate
    # counts themselves are build_report's aliasing, covered by the
    # report-shape tests in test_mapping_evaluation.py).
    assert metrics["run_integrity_violations"] == []
    assert fabricated_citation_count(results) == 0


# --- S9-01 (2): the unadjudicated disposition -------------------------------------


def _unadjudicated_truth() -> GroundTruth:
    return GroundTruth(
        expected=(ExpectedMapping(1, "AC-2", None, "SUPPORTS"),),
        absent=(),
        unadjudicated=(
            Unadjudicated(2, "AC-2"),
            Unadjudicated(3, "IA-5(1)"),
        ),
    )


def test_mapping_precision_excludes_unadjudicated_from_numerator_and_denominator() -> None:
    """A candidate on an unadjudicated (section, target) is neither a
    true nor a false positive: out of the precision numerator AND
    denominator (paren-free matches the CONTROL, parenthesized the
    ENHANCEMENT), counted as unadjudicated_hits. Unmarked candidates
    keep the legacy computation."""
    truth = _unadjudicated_truth()
    candidates = (
        _candidate("c1", (1,), "AC-2", None, "SUPPORTS"),  # precision hit
        _candidate("c2", (2,), "AC-2", None, "REFERENCES"),  # unadjudicated (control)
        _candidate("c3", (3,), "IA-5", "IA-5(1)", "SUPPORTS"),  # unadjudicated (enhancement)
        _candidate("c4", (4,), "AU-9", None, "SUPPORTS"),  # plain miss, still scored
    )
    assert mapping_precision_counts(candidates, truth) == (1, 2)
    assert unadjudicated_hit_count(candidates, truth.unadjudicated) == 2
    assert false_positive_count(candidates, truth) == 0
    metrics = compute_metrics(
        {
            "art-1": ArtifactResult(
                artifact_id="art-1",
                run_id="run-1",
                run_status="succeeded",
                stop_reason=None,
                sections=(
                    SectionRecord(1, "evaluated_with_mappings", None, locator="lines 1-15"),
                    SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),
                    SectionRecord(3, "evaluated_with_mappings", None, locator="lines 31-45"),
                    SectionRecord(4, "evaluated_with_mappings", None, locator="lines 46-60"),
                ),
                supplied=(
                    SuppliedEntry(1, 0, "AC-2", None),
                    SuppliedEntry(2, 0, "AC-2", None),
                    SuppliedEntry(3, 0, "IA-5", "IA-5(1)"),
                    SuppliedEntry(4, 0, "AU-9", None),
                ),
                candidates=candidates,
                decision_rows=0,
            )
        },
        {"art-1": truth},
    )
    assert metrics["produced_candidates"] == 4
    assert metrics["mapping_precision_scored"] == 2
    assert metrics["mapping_precision_matched"] == 1
    assert metrics["mapping_precision"] == pytest.approx(0.5)
    assert metrics["unadjudicated_hits"] == 2
    assert metrics["false_positive_mappings"] == 0


def test_unadjudicated_detail_rows_carry_identifiers_and_locators_only() -> None:
    """The detail is one row per (candidate, cited section, target) hit:
    the manifest-declared artifact file, the section ordinal, its
    persisted locator, the target identifier, and the candidate id --
    never evidence or section text."""
    truth = _unadjudicated_truth()
    candidates = (
        _candidate("c2", (2,), "AC-2", None, "REFERENCES"),
        _candidate("c3", (3,), "IA-5", "IA-5(1)", "SUPPORTS"),
    )
    results = {
        "art-1": ArtifactResult(
            artifact_id="art-1",
            run_id="run-1",
            run_status="succeeded",
            stop_reason=None,
            sections=(
                SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),
                SectionRecord(3, "evaluated_with_mappings", None, locator="lines 31-45"),
            ),
            supplied=(),
            candidates=candidates,
            decision_rows=0,
        )
    }
    files = {"art-1": SYNTHETIC_FILE}
    assert unadjudicated_detail(results, {"art-1": truth}, files) == [
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 2,
            "section_locator": "lines 16-30",
            "target_identifier": "AC-2",
            "candidate_id": "c2",
        },
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 3,
            "section_locator": "lines 31-45",
            "target_identifier": "IA-5(1)",
            "candidate_id": "c3",
        },
    ]


def test_unadjudicated_exclusion_is_candidate_level_across_cited_sections() -> None:
    """The batch's rule is candidate-level ("a matching candidate is
    neither TP nor FP"): one unadjudicated hit on ANY cited section
    excludes the whole candidate from mapping precision, even when
    another cited section carries an expected row (a multi-citation
    shape; V7 pins one citation today). The detail still names every
    unadjudicated (section, target) the candidate touched."""
    truth = GroundTruth(
        expected=(ExpectedMapping(1, "AC-2", None, "SUPPORTS"),),
        absent=(),
        unadjudicated=(Unadjudicated(2, "AC-2"),),
    )
    multi = _candidate("cx", (1, 2), "AC-2", None, "SUPPORTS")
    assert mapping_precision_counts((multi,), truth) == (0, 0)
    assert unadjudicated_hit_count((multi,), truth.unadjudicated) == 1
    assert false_positive_count((multi,), truth) == 0
    files = {"art-1": SYNTHETIC_FILE}
    assert unadjudicated_detail({"art-1": _result_for(multi)}, {"art-1": truth}, files) == [
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 2,
            "section_locator": "lines 16-30",
            "target_identifier": "AC-2",
            "candidate_id": "cx",
        }
    ]


def _result_for(*candidates: ProducedCandidate) -> ArtifactResult:
    return ArtifactResult(
        artifact_id="art-1",
        run_id="run-1",
        run_status="succeeded",
        stop_reason=None,
        sections=(
            SectionRecord(1, "evaluated_with_mappings", None, locator="lines 1-15"),
            SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),
        ),
        supplied=(
            SuppliedEntry(1, 0, "AC-2", None),
            SuppliedEntry(2, 0, "AC-2", None),
        ),
        candidates=candidates,
        decision_rows=0,
    )


# --- S9-01 (1): relationship-scoped expected absences -----------------------------


def test_relationship_scoped_absent_requires_exactly_that_relationship() -> None:
    """A relationship-scoped absence is violated only by a candidate
    carrying exactly that relationship on the (section, target); other
    relationships on the same target are NOT violations. A legacy
    absence (relationship_type None) stays relationship-agnostic."""
    truth = GroundTruth(
        expected=(),
        absent=(
            ExpectedAbsent(1, "AC-2", "SUPPORTS"),
            ExpectedAbsent(2, "IA-5", None),
        ),
    )
    supporting = _candidate("c1", (1,), "AC-2", None, "SUPPORTS")  # scoped hit
    referencing = _candidate("c2", (1,), "AC-2", None, "REFERENCES")  # scoped out
    partial = _candidate("c3", (2,), "IA-5", None, "PARTIALLY_SUPPORTS")  # legacy hit
    assert false_positive_count((supporting, referencing, partial), truth) == 2
    # The REFERENCES candidate on the SUPPORTS-scoped target is not a
    # violation of anything (the absence is scoped, the target is not
    # unadjudicated here, and no expected row exists).
    assert false_positive_count((referencing,), truth) == 0


def test_prohibited_violation_detail_names_the_candidate_and_scope() -> None:
    """S9-01 (3): one row per (candidate, cited-section) absence hit,
    after the same unadjudicated exclusion the count applies: artifact
    file, section ordinal, persisted locator, target identifier, the
    candidate's produced relationship, and the candidate id."""
    truth = GroundTruth(
        expected=(),
        absent=(
            ExpectedAbsent(1, "AC-2", "SUPPORTS"),
            ExpectedAbsent(2, "IA-5", None),
        ),
    )
    supporting = _candidate("c1", (1,), "AC-2", None, "SUPPORTS")
    referencing = _candidate("c2", (1,), "AC-2", None, "REFERENCES")
    partial = _candidate("c3", (2,), "IA-5", None, "PARTIALLY_SUPPORTS")
    results = {"art-1": _result_for(supporting, referencing, partial)}
    files = {"art-1": SYNTHETIC_FILE}
    assert prohibited_violation_detail(results, {"art-1": truth}, files) == [
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 1,
            "section_locator": "lines 1-15",
            "target_identifier": "AC-2",
            "relationship_type": "SUPPORTS",
            "candidate_id": "c1",
        },
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 2,
            "section_locator": "lines 16-30",
            "target_identifier": "IA-5",
            "relationship_type": "PARTIALLY_SUPPORTS",
            "candidate_id": "c3",
        },
    ]


def test_unadjudicated_candidate_never_counts_as_a_prohibited_violation() -> None:
    """The precedence rule: a candidate matching an unadjudicated
    (section, target) is excluded from the absence check entirely --
    even in the multi-citation corner where another cited section hits
    a real absence (V7 pins one citation, so the corner is
    theoretical; the batch's "neither TP nor FP" decides it)."""
    truth = GroundTruth(
        expected=(),
        absent=(ExpectedAbsent(1, "AC-2", None),),
        unadjudicated=(Unadjudicated(2, "AC-2"),),
    )
    corner = _candidate("cx", (1, 2), "AC-2", None, "SUPPORTS")
    # Section 2 is unadjudicated for AC-2 -> the whole candidate is out,
    # including its section-1 absence hit on the same control.
    assert false_positive_count((corner,), truth) == 0
    files = {"art-1": SYNTHETIC_FILE}
    detail = prohibited_violation_detail({"art-1": _result_for(corner)}, {"art-1": truth}, files)
    assert detail == []
    # The same candidate without the unadjudicated citation IS a violation.
    plain = _candidate("cy", (1,), "AC-2", None, "SUPPORTS")
    assert false_positive_count((plain,), truth) == 1


# --- S9-01 (3): section-failure and report-level detail ---------------------------


def test_section_failure_detail_rows_carry_locator_and_attempts() -> None:
    results, _, files = _scenario()
    assert section_failure_detail(results, files) == [
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 4,
            "section_locator": "lines 46-60",
            "failure_category": "invalid_output",
            "attempt_count": 0,
        }
    ]
    assert section_failure_detail({}, {}) == []


def test_report_schema_v3_carries_detail_blocks_and_printed_lines() -> None:
    """build_report (schema_version 3, additive): the three detail rows
    ride inside ``metrics``; format_report prints the unadjudicated row
    and the detail lines. On the legacy-shaped scenario the detail is
    the one prohibited violation + the one failed section, and the
    mapping-precision line keeps the legacy denominator wording."""
    results, truth_by_artifact, files = _scenario()
    report = build_report(
        manifest=_report_manifest(),
        manifest_sha256="a" * 64,
        model_id="dev-generation",
        context_tokens=8192,
        runtime_version="b12480-test",
        embedding_model_id="dev-embedding",
        generation_config=GenerationServerConfig(
            model_path=Path("/models/synthetic.gguf"), model_id="dev-generation"
        ),
        results=results,
        file_by_artifact=files,
        ground_truth_by_artifact=truth_by_artifact,
        wall_seconds=12.5,
    )
    assert report["schema_version"] == 3
    metrics = report["metrics"]
    assert metrics["prohibited_mapping_violations_detail"] == [
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 5,
            "section_locator": "lines 61-75",
            "target_identifier": "AC-2",
            "relationship_type": "SUPPORTS",
            "candidate_id": "c2",
        }
    ]
    assert metrics["section_failures_detail"] == [
        {
            "artifact_file": SYNTHETIC_FILE,
            "section_index": 4,
            "section_locator": "lines 46-60",
            "failure_category": "invalid_output",
            "attempt_count": 0,
        }
    ]
    assert metrics["unadjudicated_hits"] == 0
    assert metrics["unadjudicated_detail"] == []
    text = format_report(report)
    assert (
        "mapping_precision=0.2500 (1/4 produced candidates)" in text
    ), "legacy wording kept while nothing is excluded"
    assert "    prohibited: " + f"{SYNTHETIC_FILE} s5 (lines 61-75) target=AC-2 " in text
    assert "  unadjudicated_hits=0 " in text
    assert "  section_failures_detail: 1 row(s)" in text
    assert f"    {SYNTHETIC_FILE} s4 (lines 46-60) invalid_output attempts=0" in text
    assert text.count(HONESTY_SENTENCE) == 2

    # The unadjudicated scenario: the printed precision line names the
    # scored denominator and the exclusion count.
    truth = _unadjudicated_truth()
    candidates = (
        _candidate("c1", (1,), "AC-2", None, "SUPPORTS"),
        _candidate("c2", (2,), "AC-2", None, "REFERENCES"),
        _candidate("c3", (3,), "IA-5", "IA-5(1)", "SUPPORTS"),
    )
    unadj_results = {
        "art-1": ArtifactResult(
            artifact_id="art-1",
            run_id="run-1",
            run_status="succeeded",
            stop_reason=None,
            sections=(
                SectionRecord(1, "evaluated_with_mappings", None, locator="lines 1-15"),
                SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),
                SectionRecord(3, "evaluated_with_mappings", None, locator="lines 31-45"),
            ),
            supplied=(
                SuppliedEntry(1, 0, "AC-2", None),
                SuppliedEntry(2, 0, "AC-2", None),
                SuppliedEntry(3, 0, "IA-5", "IA-5(1)"),
            ),
            candidates=candidates,
            decision_rows=0,
        )
    }
    report = build_report(
        manifest=_report_manifest(),
        manifest_sha256="a" * 64,
        model_id="dev-generation",
        context_tokens=8192,
        runtime_version="b12480-test",
        embedding_model_id="dev-embedding",
        generation_config=GenerationServerConfig(
            model_path=Path("/models/synthetic.gguf"), model_id="dev-generation"
        ),
        results=unadj_results,
        file_by_artifact=files,
        ground_truth_by_artifact={"art-1": truth},
        wall_seconds=1.0,
    )
    assert report["metrics"]["unadjudicated_hits"] == 2
    assert len(report["metrics"]["unadjudicated_detail"]) == 2
    # c1 is the only scored candidate (c2 and c3 both touch an
    # unadjudicated target), so the scored precision is 1/1.
    assert report["metrics"]["mapping_precision_scored"] == 1
    assert report["metrics"]["mapping_precision_matched"] == 1
    text = format_report(report)
    assert (
        "mapping_precision=1.0000 (1/1 produced candidates scored, "
        "2 unadjudicated excluded)" in text
    )
    assert f"    unadjudicated: {SYNTHETIC_FILE} s2 (lines 16-30) target=AC-2 candidate=c2" in text


def test_report_detail_is_json_serializable(tmp_path: Path) -> None:
    """The detail blocks ride through the report writer unchanged (the
    JSON round-trip the S7 runner pins)."""
    results, truth_by_artifact, files = _scenario()
    report = build_report(
        manifest=_report_manifest(),
        manifest_sha256="b" * 64,
        model_id="dev-generation",
        context_tokens=8192,
        runtime_version="b12480-test",
        embedding_model_id="dev-embedding",
        generation_config=GenerationServerConfig(
            model_path=Path("/models/synthetic.gguf"), model_id="dev-generation"
        ),
        results=results,
        file_by_artifact=files,
        ground_truth_by_artifact=truth_by_artifact,
        wall_seconds=1.0,
    )
    written = write_mapping_report(report, tmp_path / "results")
    payload = json.loads(written.read_text(encoding="utf-8"))
    assert (
        payload["metrics"]["prohibited_mapping_violations_detail"]
        == (report["metrics"]["prohibited_mapping_violations_detail"])
    )
    assert (
        payload["metrics"]["section_failures_detail"]
        == (report["metrics"]["section_failures_detail"])
    )


# --- S9-01: the loader's identifier-space mapping ---------------------------------


def test_ground_truth_for_maps_s9_fields_to_identifier_space() -> None:
    """_ground_truth_for (the live runner's adapter) carries the S9-01
    fields into the metrics' identifier space: an absence's relationship
    scope and the unadjudicated (section, target) pairs."""
    entry = LoaderArtifact(
        file=SYNTHETIC_FILE,
        format="txt",
        category="realistic",
        scenarios=(1,),
        rationale="adapter-shape fixture",
        expected_mappings=(),
        expected_absent=(
            LoaderAbsent(section_index=1, control_identifier="AU-9", relationship_type="SUPPORTS"),
        ),
        unadjudicated=(LoaderUnadjudicated(section_index=2, control_identifier="IA-5(1)"),),
    )
    seeded = SeededDataset(
        assessment_id="a",
        release_id="r",
        artifacts=(SeededArtifact(artifact_id="art-1", entry=entry, section_ids=()),),
    )
    truth = _ground_truth_for(seeded)
    assert truth["art-1"].absent == (ExpectedAbsent(1, "AU-9", "SUPPORTS"),)
    assert truth["art-1"].unadjudicated == (Unadjudicated(2, "IA-5(1)"),)


# --- S9-01: loader behaviour on copies of the shipped tree ------------------------


@pytest.fixture(scope="module")
def shipped() -> Any:
    return json.loads((dataset_root() / MANIFEST_FILENAME).read_text(encoding="utf-8"))


@pytest.fixture()
def tmp_root(tmp_path: Path) -> Path:
    root = tmp_path / "ds"
    shutil.copytree(dataset_root(), root)
    return root


@pytest.fixture
def database(tmp_path: Path, seed_data_dir: SeedDataDir) -> Iterator[Database]:
    db = initialize_database(seed_data_dir(tmp_path / "data"))
    try:
        yield db
    finally:
        db.dispose()


def _write_manifest(root: Path, payload: Any) -> None:
    (root / MANIFEST_FILENAME).write_text(json.dumps(payload), encoding="utf-8")


def _entry(payload: Any, file: str) -> dict[str, Any]:
    return next(e for e in payload["artifacts"] if e["file"] == file)


def _refused_artifacts(root: Path, code: str, relative: str) -> None:
    with pytest.raises(MappingDatasetError) as excinfo:
        load_artifacts(root)
    assert str(excinfo.value) == f"{code}: {relative}"


def test_absent_relationship_type_loads_when_in_vocabulary(tmp_root: Path, shipped: Any) -> None:
    """S9-01 (1): an absence may scope itself to a closed-vocabulary
    relationship; the 1.1.0 absents (no field) load unchanged."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_absent"][0]["relationship_type"] = "CONFLICTS_WITH"
    _write_manifest(tmp_root, payload)
    manifest = load_manifest(tmp_root)
    absent = next(a for e in manifest.artifacts if e.file == P1 for a in e.expected_absent)
    assert absent.relationship_type == "CONFLICTS_WITH"
    loaded = load_artifacts(tmp_root)
    assert len(loaded) == len(manifest.artifacts)


def test_absent_relationship_type_outside_vocabulary_is_refused(
    tmp_root: Path, shipped: Any
) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_absent"][0]["relationship_type"] = "OVERRIDES"
    _write_manifest(tmp_root, payload)
    with pytest.raises(MappingDatasetError) as excinfo:
        load_manifest(tmp_root)
    assert str(excinfo.value) == "dataset_invalid"


def test_unadjudicated_list_loads_and_resolves(
    tmp_root: Path, shipped: Any, database: Database
) -> None:
    """S9-01 (2): the unadjudicated list loads on a content artifact and
    its target identifiers resolve against the real catalog release
    (ground truth is pinned to real framework data, whatever the
    disposition)."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 1, "control_identifier": "AU-9"}]
    _write_manifest(tmp_root, payload)
    manifest = load_manifest(tmp_root)
    entry = next(e for e in manifest.artifacts if e.file == P1)
    assert entry.unadjudicated[0].section_index == 1
    assert entry.unadjudicated[0].control_identifier == "AU-9"
    loaded = load_artifacts(tmp_root)
    resolved = resolve_ground_truth(database, loaded)
    assert resolved["AU-9"].kind == "control"


def test_unadjudicated_identifier_must_resolve(
    tmp_root: Path, shipped: Any, database: Database
) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 1, "control_identifier": "XX-99"}]
    _write_manifest(tmp_root, payload)
    loaded = load_artifacts(tmp_root)
    with pytest.raises(MappingDatasetError) as excinfo:
        resolve_ground_truth(database, loaded)
    assert str(excinfo.value) == "unresolved_identifier: XX-99"


def test_unadjudicated_overlap_with_expected_mapping_is_refused(
    tmp_root: Path, shipped: Any
) -> None:
    """One (section, target) may appear in at most one disposition
    list -- compared at base control, so an enhancement identifier
    collides with a mapped pair whose control is the same base."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 2, "control_identifier": "AC-2"}]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_overlap", P1)

    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 2, "control_identifier": "AC-2(7)"}]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_overlap", P1)


def test_sibling_enhancements_mapped_and_unadjudicated_coexist(
    tmp_root: Path, shipped: Any
) -> None:
    """S9-03c director ruling: two DIFFERENT sibling enhancements do not
    collide -- IA-5(1) mapped and IA-5(6) unadjudicated on the same
    section are distinct targets, so the dataset loads and keeps the
    unadjudicated row."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 3, "control_identifier": "IA-5(6)"}]
    _write_manifest(tmp_root, payload)
    loaded = load_artifacts(tmp_root)
    entry = next(e for e in loaded if e.entry.file == P1)
    assert len(entry.entry.unadjudicated) == 1
    assert entry.entry.unadjudicated[0].control_identifier == "IA-5(6)"
    assert entry.entry.unadjudicated[0].section_index == 3


def test_base_mapped_and_enhancement_unadjudicated_still_refused(
    tmp_root: Path, shipped: Any
) -> None:
    """S9-03c: a mapped BASE control still collides with an
    unadjudicated claim on any of its enhancements (same section)."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 2, "control_identifier": "AC-2(3)"}]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_overlap", P1)


def test_enhancement_mapped_and_base_unadjudicated_still_refused(
    tmp_root: Path, shipped: Any
) -> None:
    """S9-03c: an unadjudicated BASE control still collides with a
    mapped enhancement of that control (same section)."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 3, "control_identifier": "IA-5"}]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_overlap", P1)


def test_identical_unadjudicated_and_mapped_target_still_refused(
    tmp_root: Path, shipped: Any
) -> None:
    """S9-03c: identical identifiers collide as before -- here via the
    mapped row's ENHANCEMENT target (IA-5(1)), not its control."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 3, "control_identifier": "IA-5(1)"}]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_overlap", P1)


def test_unadjudicated_overlap_with_expected_absent_is_refused(
    tmp_root: Path, shipped: Any
) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 5, "control_identifier": "AU-11"}]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_overlap", P1)


def test_unadjudicated_out_of_range_is_refused(tmp_root: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [{"section_index": 99, "control_identifier": "AU-9"}]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_out_of_range", P1)


def test_unadjudicated_duplicate_is_refused(tmp_root: Path, shipped: Any) -> None:
    """The same (section, target) twice in one list -- exactly, or via
    the base-control collision -- refuses the dataset."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [
        {"section_index": 1, "control_identifier": "AU-9"},
        {"section_index": 1, "control_identifier": "AU-9"},
    ]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_duplicate", P1)

    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["unadjudicated"] = [
        {"section_index": 1, "control_identifier": "AU-9"},
        {"section_index": 1, "control_identifier": "AU-9(2)"},
    ]
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_duplicate", P1)


def test_adversarial_entry_with_unadjudicated_is_refused(tmp_root: Path, shipped: Any) -> None:
    """Adversarial entries carry no ground truth by construction -- the
    S9-01 list is ground truth too."""
    payload = copy.deepcopy(shipped)
    adversarial = "adversarial/instruction-override-memo.txt"
    _entry(payload, adversarial)["unadjudicated"] = [
        {"section_index": 1, "control_identifier": "AC-2"}
    ]
    _write_manifest(tmp_root, payload)
    with pytest.raises(MappingDatasetError) as excinfo:
        load_manifest(tmp_root)
    assert str(excinfo.value) == "dataset_invalid"


def test_s9_fields_coexist_on_one_entry(tmp_root: Path, shipped: Any) -> None:
    """A scoped absence and an unadjudicated target on DIFFERENT
    (section, base) pairs load together."""
    payload = copy.deepcopy(shipped)
    entry = _entry(payload, P1)
    entry["expected_absent"][0]["relationship_type"] = "SUPPORTS"
    entry["unadjudicated"] = [{"section_index": 1, "control_identifier": "AU-9"}]
    _write_manifest(tmp_root, payload)
    manifest = load_manifest(tmp_root)
    loaded_entry = next(e for e in manifest.artifacts if e.file == P1)
    assert loaded_entry.expected_absent[0].relationship_type == "SUPPORTS"
    assert len(loaded_entry.unadjudicated) == 1
    assert load_artifacts(tmp_root)


# --- S9-01b: per-artifact matching (the cross-artifact pooling fix) ---------------


def _two_artifact_results() -> tuple[dict[str, ArtifactResult], dict[str, GroundTruth]]:
    """Artifact A expects (2, AC-2, None, SUPPORTS) and supplies only an
    unrelated control at its section 2; artifact B supplies AND produces
    exactly that (section, target, relationship) -- a collision the
    pre-S9-01b pooled matching credited -- plus its own expected row,
    which it supplies and produces. Both artifacts are integrity-clean
    (every citation is supplied in its own artifact)."""
    a_truth = GroundTruth(
        expected=(ExpectedMapping(2, "AC-2", None, "SUPPORTS"),),
        absent=(),
    )
    b_truth = GroundTruth(
        expected=(ExpectedMapping(3, "AU-9", None, "SUPPORTS"),),
        absent=(),
    )
    a_result = ArtifactResult(
        artifact_id="art-a",
        run_id="run-a",
        run_status="succeeded",
        stop_reason=None,
        sections=(SectionRecord(2, "evaluated_no_mappings", None, locator="lines 16-30"),),
        supplied=(SuppliedEntry(2, 0, "CM-6", None),),
        candidates=(),
        decision_rows=0,
    )
    b_result = ArtifactResult(
        artifact_id="art-b",
        run_id="run-b",
        run_status="succeeded",
        stop_reason=None,
        sections=(
            SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),
            SectionRecord(3, "evaluated_with_mappings", None, locator="lines 31-45"),
        ),
        supplied=(
            SuppliedEntry(2, 0, "AC-2", None),
            SuppliedEntry(3, 0, "AU-9", None),
        ),
        candidates=(
            _candidate("b1", (3,), "AU-9", None, "SUPPORTS", run_id="run-b"),
            _candidate("b2", (2,), "AC-2", None, "SUPPORTS", run_id="run-b"),
        ),
        decision_rows=0,
    )
    return {"art-a": a_result, "art-b": b_result}, {"art-a": a_truth, "art-b": b_truth}


def test_cross_artifact_matches_are_never_credited() -> None:
    """S9-01b: a candidate/supplied entry in artifact B never satisfies
    artifact A's ground truth, even at the same section ordinal. B
    produces the exact (section, target, relationship) ONLY A expects:
    under the pre-fix pooled matching this credited A's recall,
    B's precision, the relationship/citation records and the ranking;
    per-artifact matching credits only each artifact's own truth."""
    results, truth_by_artifact = _two_artifact_results()
    metrics = compute_metrics(results, truth_by_artifact)
    # Retrieval recall: B's own expectation recalled; A's NOT credited
    # from B's section-2 AC-2 supply (pooled would say 2/2).
    assert metrics["retrieval_recall_hits"] == 1
    assert metrics["retrieval_recall_expected"] == 2
    # Retrieval precision: B's AC-2 entry does not hit A's expected pair
    # (pooled would say 2 of 3 supplied entries).
    assert metrics["retrieval_precision_hits"] == 1
    assert metrics["supplied_entries"] == 3
    # Mapping precision: b2 is a scored miss for B (pooled would match it).
    assert metrics["mapping_precision_matched"] == 1
    assert metrics["mapping_precision_scored"] == 2
    # Mapping recall: A's expectation unrecalled (pooled would say 2/2).
    assert metrics["mapping_recall_matched"] == 1
    assert metrics["mapping_recall_expected"] == 2
    assert metrics["false_negative_mappings"] == 1
    # Relationship accuracy: only b1's record exists (pooled would also
    # record b2@(2) as an accurate SUPPORTS hit).
    assert metrics["relationship_accuracy_hits"] == 1
    assert metrics["relationship_accuracy_records"] == 1
    # Citation accuracy: only b1 enters (pooled would count b2's citation).
    assert metrics["citation_accuracy_hits"] == 1
    assert metrics["citation_accuracy"] == pytest.approx(1.0)
    # Ranking: only B's own section hit (pooled would hit both sections).
    assert metrics["ranking"].sections_with_ground_truth == 2
    assert metrics["ranking"].sections_with_hit == 1
    assert metrics["ranking"].best_ranks == (1,)
    # Miss attribution: A's expectation is a retrieval miss of A's OWN
    # supply -- never a reasoning failure invented from B's production.
    assert metrics["miss_attribution"] == {
        "retrieval_misses": 1,
        "relationship_mismatches": 0,
        "reasoning_failures": 0,
    }
    assert metrics["false_positive_mappings"] == 0
    assert metrics["run_integrity_violations"] == []

    # The contrast that pins the delta: the SAME records as ONE artifact
    # (A's expectations + B's production) DO credit the collision --
    # per-artifact matching changes exactly the cross-artifact case.
    merged_truth = GroundTruth(
        expected=(
            ExpectedMapping(2, "AC-2", None, "SUPPORTS"),
            ExpectedMapping(3, "AU-9", None, "SUPPORTS"),
        ),
        absent=(),
    )
    b_result = results["art-b"]
    single = compute_metrics({"art-1": b_result}, {"art-1": merged_truth})
    assert single["mapping_recall_matched"] == 2
    assert single["mapping_precision_matched"] == 2
    assert single["retrieval_recall_hits"] == 2
    assert single["relationship_accuracy_records"] == 2
    assert single["citation_accuracy_hits"] == 2


def test_cross_artifact_absent_is_not_a_violation() -> None:
    """A (section, target) that is an expected_absent of artifact A only
    is NOT violated by artifact B producing it (B's own truth expects it
    there); the violation detail stays empty and the single-artifact
    contrast still counts it."""
    a_truth = GroundTruth(expected=(), absent=(ExpectedAbsent(2, "AC-2"),))
    b_truth = GroundTruth(expected=(ExpectedMapping(2, "AC-2", None, "SUPPORTS"),), absent=())
    a_result = ArtifactResult(
        artifact_id="art-a",
        run_id="run-a",
        run_status="succeeded",
        stop_reason=None,
        sections=(SectionRecord(2, "evaluated_no_mappings", None, locator="lines 16-30"),),
        supplied=(),
        candidates=(),
        decision_rows=0,
    )
    b_result = ArtifactResult(
        artifact_id="art-b",
        run_id="run-b",
        run_status="succeeded",
        stop_reason=None,
        sections=(SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),),
        supplied=(SuppliedEntry(2, 0, "AC-2", None),),
        candidates=(_candidate("b2", (2,), "AC-2", None, "SUPPORTS", run_id="run-b"),),
        decision_rows=0,
    )
    results = {"art-a": a_result, "art-b": b_result}
    truth_by_artifact = {"art-a": a_truth, "art-b": b_truth}
    metrics = compute_metrics(results, truth_by_artifact)
    assert metrics["false_positive_mappings"] == 0
    files = {"art-a": "a.txt", "art-b": "b.txt"}
    assert prohibited_violation_detail(results, truth_by_artifact, files) == []
    # Single-artifact contrast: the same candidate against A's truth IS
    # a prohibited violation.
    single = compute_metrics({"art-1": b_result}, {"art-1": a_truth})
    assert single["false_positive_mappings"] == 1


def test_cross_artifact_unadjudicated_is_not_applied() -> None:
    """An unadjudicated (section, target) of artifact A only never
    excludes artifact B's candidate: no unadjudicated hit, no detail
    row, and B's candidate stays in B's precision denominator (its own
    true positive). The single-artifact contrast still excludes it."""
    a_truth = GroundTruth(
        expected=(),
        absent=(),
        unadjudicated=(Unadjudicated(2, "AC-2"),),
    )
    b_truth = GroundTruth(expected=(ExpectedMapping(2, "AC-2", None, "SUPPORTS"),), absent=())
    b_result = ArtifactResult(
        artifact_id="art-b",
        run_id="run-b",
        run_status="succeeded",
        stop_reason=None,
        sections=(SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),),
        supplied=(SuppliedEntry(2, 0, "AC-2", None),),
        candidates=(_candidate("b2", (2,), "AC-2", None, "SUPPORTS", run_id="run-b"),),
        decision_rows=0,
    )
    results = {"art-a": _empty_result("art-a"), "art-b": b_result}
    truth_by_artifact = {"art-a": a_truth, "art-b": b_truth}
    metrics = compute_metrics(results, truth_by_artifact)
    assert metrics["unadjudicated_hits"] == 0
    assert metrics["mapping_precision_scored"] == 1
    assert metrics["mapping_precision_matched"] == 1
    files = {"art-a": "a.txt", "art-b": "b.txt"}
    assert unadjudicated_detail(results, truth_by_artifact, files) == []
    # Single-artifact contrast: against A's truth the candidate is an
    # unadjudicated hit, excluded from precision entirely.
    single = compute_metrics({"art-1": b_result}, {"art-1": a_truth})
    assert single["unadjudicated_hits"] == 1
    assert single["mapping_precision_scored"] == 0
    assert single["mapping_precision_matched"] == 0


def _empty_result(artifact_id: str) -> ArtifactResult:
    return ArtifactResult(
        artifact_id=artifact_id,
        run_id=f"run-{artifact_id}",
        run_status="succeeded",
        stop_reason=None,
        sections=(SectionRecord(2, "evaluated_no_mappings", None, locator="lines 16-30"),),
        supplied=(),
        candidates=(),
        decision_rows=0,
    )


def test_unadjudicated_exclusion_applies_to_per_relationship_precision() -> None:
    """D1: an unadjudicated-matching candidate is in NO precision
    denominator -- the per-relationship rows exclude it from both
    ``precision_candidates`` and ``precision_hits`` of its relationship
    (recall is over expected rows and unaffected)."""
    truth = _unadjudicated_truth()
    candidates = (
        _candidate("c1", (1,), "AC-2", None, "SUPPORTS"),  # scored hit
        _candidate("c2", (2,), "AC-2", None, "REFERENCES"),  # unadjudicated
        _candidate("c3", (3,), "IA-5", "IA-5(1)", "SUPPORTS"),  # unadjudicated
    )
    counts = per_relationship_counts(candidates, truth)
    # REFERENCES: its only candidate is unadjudicated -> empty precision
    # denominator (n/a), never a 0/1 deflation.
    assert (counts["REFERENCES"].precision_hits, counts["REFERENCES"].precision_total) == (0, 0)
    assert _rate(counts["REFERENCES"].precision_hits, counts["REFERENCES"].precision_total) is None
    # SUPPORTS: c1 scored; c3 unadjudicated -> excluded here too.
    assert (counts["SUPPORTS"].precision_hits, counts["SUPPORTS"].precision_total) == (1, 1)
    # Recall unaffected: the one expected row is recalled.
    assert (counts["SUPPORTS"].recall_hits, counts["SUPPORTS"].recall_total) == (1, 1)
    # Harness-level: the metrics dict carries the same exclusions
    # (integrity-clean result: every citation supplied in its section).
    result = ArtifactResult(
        artifact_id="art-1",
        run_id="run-1",
        run_status="succeeded",
        stop_reason=None,
        sections=(
            SectionRecord(1, "evaluated_with_mappings", None, locator="lines 1-15"),
            SectionRecord(2, "evaluated_with_mappings", None, locator="lines 16-30"),
            SectionRecord(3, "evaluated_with_mappings", None, locator="lines 31-45"),
        ),
        supplied=(
            SuppliedEntry(1, 0, "AC-2", None),
            SuppliedEntry(2, 0, "AC-2", None),
            SuppliedEntry(3, 0, "IA-5", "IA-5(1)"),
        ),
        candidates=candidates,
        decision_rows=0,
    )
    metrics = compute_metrics({"art-1": result}, {"art-1": truth})
    assert metrics["per_relationship"]["REFERENCES"]["precision_candidates"] == 0
    assert metrics["per_relationship"]["REFERENCES"]["precision"] is None
    assert metrics["per_relationship"]["SUPPORTS"]["precision_candidates"] == 1
    assert metrics["per_relationship"]["SUPPORTS"]["precision_hits"] == 1
    assert metrics["run_integrity_violations"] == []
    # With no unadjudicated rows the per-relationship computation is the
    # 1.1.0 one (covered by the legacy test and the S8-11-03 helper
    # tests in test_mapping_evaluation.py).
