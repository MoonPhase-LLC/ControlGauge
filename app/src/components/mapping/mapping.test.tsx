import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  AnalysisRunOut,
  AnalysisStatus,
  Artifact,
  CoverageSignalsOut,
  DecisionStatus,
  MappingCandidateOut,
  SectionResultOut,
} from "@/service/types";
import { MappingsPanel } from "./MappingsPanel";
import {
  ANALYSIS_FAILURE_CATEGORIES,
  ANALYSIS_STATUS_LABELS,
  ANALYSIS_STOP_REASONS,
  CAPTION_AUTHORITY,
  CAPTION_CONFIDENCE,
  DECISION_NOTES_MAX,
  DECISION_STATUS_LABELS,
  OLDER_ANALYSIS_COPY,
  REVISION_CONFLICT_COPY,
  RELATIONSHIP_LABELS,
  SUPERSEDE_COPY,
  confidenceText,
  describeFailureCategory,
  describeStopReason,
  isTerminalStatus,
} from "./mappingText";

// Sprint 8 mapping review UI over Tauri's IPC mock (the evidence/ pattern).
// The real Rust/Python path is covered by cargo test and pytest. Mock
// handlers read the RAW camelCase invoke keys (`args.artifactId`) while
// response bodies are snake_case (the mockIPC gotcha).

const ASSESSMENT = "11111111-1111-4111-8111-000000000001";
const ARTIFACT_1 = "22222222-2222-4222-8222-000000000001";
const ARTIFACT_2 = "22222222-2222-4222-8222-000000000002";
// Distinct id prefixes make run-linkage assertions unambiguous.
const RUN_A = "aaaaaaaa-0000-4000-8000-000000000001"; // older, succeeded
const RUN_B = "bbbbbbbb-0000-4000-8000-000000000002"; // newer, succeeded
const RUN_C = "cccccccc-0000-4000-8000-000000000003"; // in flight

const LIMITS = {
  max_file_bytes: 50 * 1024 * 1024,
  max_files_per_batch: 50,
  max_artifacts_per_assessment: 1000,
  max_assessment_bytes: 2 * 1024 * 1024 * 1024,
};

function artifact(n: number, overrides: Partial<Artifact> = {}): Artifact {
  return {
    id: `22222222-2222-4222-8222-${String(n).padStart(12, "0")}`,
    assessment_id: ASSESSMENT,
    filename: `evidence-${n}.txt`,
    sha256: "0".repeat(64),
    size_bytes: 1234,
    format: "txt",
    mime_type: "text/plain",
    parse_status: "parsed",
    parse_detail: null,
    parser_version: "cg-parsers/1",
    section_count: 2,
    uploaded_at: "2026-12-01T10:00:00Z",
    parsed_at: "2026-12-01T10:00:05Z",
    classification: "policy",
    classification_source: "ai",
    ...overrides,
  };
}

function sectionResult(n: number, overrides: Partial<SectionResultOut> = {}): SectionResultOut {
  return {
    id: `55555555-5555-4555-8555-${String(n).padStart(12, "0")}`,
    artifact_section_id: `66666666-6666-4666-8666-${String(n).padStart(12, "0")}`,
    locator: `page 1, section ${n}`,
    sequence_index: n - 1,
    outcome: "evaluated_with_mappings",
    failure_category: null,
    attempt_count: 1,
    started_at: "2026-12-01T10:01:00Z",
    completed_at: "2026-12-01T10:01:10Z",
    supplied_target_count: 3,
    ...overrides,
  };
}

function pendingSections(): SectionResultOut[] {
  return [
    sectionResult(1, { outcome: "pending", started_at: null, completed_at: null }),
    sectionResult(2, { outcome: "pending", started_at: null, completed_at: null }),
  ];
}

function run(id: string, status: AnalysisStatus, overrides: Partial<AnalysisRunOut> = {}): AnalysisRunOut {
  return {
    id,
    artifact_id: ARTIFACT_1,
    status,
    stop_reason: null,
    superseded_by_analysis_run_id: null,
    model_provider: "local_model",
    model_display_name: "Fixture Model 7B",
    model_version: "b12480",
    model_digest: "a".repeat(64),
    embedding_model_provider: "local_model",
    embedding_model_display_name: "Fixture Embed Small",
    embedding_model_version: "b12480",
    embedding_model_digest: "b".repeat(64),
    embedding_dimensions: 768,
    embedding_normalization: "euclidean",
    embedding_similarity_metric: "cosine",
    embedding_config_version: "1",
    framework_id: "77777777-7777-4777-8777-000000000001",
    framework_version: "1.1.1",
    parser_version: "cg-parsers/1",
    chunker_version: "sprint4-structural-v1",
    retrieval_top_n: 8,
    retrieval_config_version: "1",
    prompt_template_version: "1",
    created_at: "2026-12-01T10:00:30Z",
    started_at: status === "queued" ? null : "2026-12-01T10:00:31Z",
    completed_at: isTerminalStatus(status) ? "2026-12-01T10:01:30Z" : null,
    section_results: [sectionResult(1), sectionResult(2)],
    ...overrides,
  };
}

function candidate(n: number, overrides: Partial<MappingCandidateOut> = {}): MappingCandidateOut {
  return {
    id: `d0000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    artifact_id: ARTIFACT_1,
    analysis_run_id: RUN_A,
    source: "ai",
    control_id: `88888888-8888-4888-8888-${String(n).padStart(12, "0")}`,
    control_identifier: "AC-2",
    control_title: "Access enforcement",
    enhancement_id: null,
    enhancement_identifier: null,
    relationship_type: "SUPPORTS",
    confidence: 0.91,
    reasoning_summary: "The section describes how access to systems is enforced.",
    retrieval_method: "hybrid",
    created_at: "2026-12-01T10:01:30Z",
    current_decision: null,
    run_status: "succeeded",
    run_superseded: false,
    ...overrides,
  };
}

function coverageRow(n: number, overrides: Partial<CoverageSignalsOut> = {}): CoverageSignalsOut {
  return {
    control_id: `88888888-8888-4888-8888-${String(n).padStart(12, "0")}`,
    control_identifier: "AC-2",
    enhancement_id: null,
    enhancement_identifier: null,
    support_present: false,
    partial_support_present: false,
    confirmed_conflict: false,
    references_only: false,
    review_pending: false,
    analysis_incomplete: false,
    ...overrides,
  };
}

type World = {
  artifacts: Artifact[];
  /** artifact id -> runs, newest first (the service's list order). */
  runs: Record<string, AnalysisRunOut[]>;
  candidates: MappingCandidateOut[];
  coverage: CoverageSignalsOut[];
  /** candidate id -> cited sections (the detail route's join). */
  details: Record<string, { artifact_section_id: string; locator: string }[]>;
  calls: { cmd: string; args: Record<string, unknown> }[];
};

function findRun(world: World, runId: string): AnalysisRunOut | undefined {
  return Object.values(world.runs)
    .flat()
    .find((r) => r.id === runId);
}

function mockWorld(
  init: Partial<World> = {},
  extra?: (cmd: string, args: Record<string, unknown>, world: World) => unknown,
): World {
  const world: World = {
    artifacts: [],
    runs: {},
    candidates: [],
    coverage: [],
    details: {},
    calls: [],
    ...init,
  };
  let created = 0;
  mockIPC((cmd, args) => {
    const a = (args ?? {}) as Record<string, unknown>;
    world.calls.push({ cmd, args: a });
    if (extra) {
      const handled = extra(cmd, a, world);
      if (handled !== undefined) return handled;
    }
    if (cmd === "list_artifacts") {
      return {
        artifacts: world.artifacts,
        total: world.artifacts.length,
        total_bytes: world.artifacts.reduce((n, x) => n + x.size_bytes, 0),
        limit: 200,
        offset: 0,
        limits: LIMITS,
      };
    }
    if (cmd === "list_artifact_analysis_runs") {
      return { artifact_id: a.artifactId, analysis_runs: world.runs[a.artifactId as string] ?? [] };
    }
    if (cmd === "create_artifact_analysis_run") {
      created += 1;
      const id = `dddddddd-0000-4000-8000-${String(created).padStart(12, "0")}`;
      const queued = run(id, "queued", { artifact_id: a.artifactId as string, section_results: pendingSections() });
      world.runs[a.artifactId as string] = [queued, ...(world.runs[a.artifactId as string] ?? [])];
      return { analysis_run_id: id };
    }
    if (cmd === "get_analysis_run") {
      const found = findRun(world, a.runId as string);
      if (!found) throw new Error("run not found");
      return found;
    }
    if (cmd === "cancel_analysis_run") {
      const found = findRun(world, a.runId as string);
      if (found) {
        found.status = "cancelled";
        found.stop_reason = "cancelled_by_user";
        found.completed_at = "2026-12-01T10:05:00Z";
      }
      return found;
    }
    if (cmd === "supersede_analysis_run") {
      const found = findRun(world, a.runId as string);
      if (found) found.superseded_by_analysis_run_id = a.supersededByAnalysisRunId as string;
      return found;
    }
    if (cmd === "list_assessment_mapping_candidates") {
      const artifactFilter = a.artifactId as string | null;
      return {
        assessment_id: ASSESSMENT,
        candidates: world.candidates.filter(
          (c) => !artifactFilter || c.artifact_id === artifactFilter,
        ),
      };
    }
    if (cmd === "get_mapping_candidate") {
      const found = world.candidates.find((c) => c.id === a.candidateId);
      if (!found) throw new Error("candidate not found");
      return { ...found, citations: world.details[found.id] ?? [] };
    }
    if (cmd === "decide_mapping_candidate") {
      const found = world.candidates.find((c) => c.id === a.candidateId);
      const revision = (a.expectedRevision as number) + 1;
      const decidedAt = "2026-12-01T11:00:00Z";
      if (found) {
        found.current_decision = {
          status: a.status as DecisionStatus,
          revision,
          decided_at: decidedAt,
        };
      }
      return {
        id: `e0000000-0000-4000-8000-${String(revision).padStart(12, "0")}`,
        mapping_candidate_id: a.candidateId,
        revision,
        status: a.status,
        decided_by: "local-analyst",
        notes: (a.notes as string | null) ?? null,
        decided_at: decidedAt,
      };
    }
    if (cmd === "get_assessment_coverage_signals") {
      return { assessment_id: ASSESSMENT, targets: world.coverage };
    }
    throw new Error(`unexpected command ${cmd}`);
  });
  return world;
}

afterEach(() => {
  clearMocks();
  vi.useRealTimers();
});

// --- Run affordances (§9.2) ---------------------------------------------------

describe("analysis run affordances", () => {
  it("shows an empty state before any evidence exists", async () => {
    mockWorld();
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    expect(await screen.findByText("No evidence has been uploaded to this assessment yet.")).toBeVisible();
    expect(screen.getByText(/No mappings have been suggested yet/)).toBeVisible();
    expect(screen.getByText("No framework targets to report.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Analyze" })).toBeNull();
  });

  it("offers Analyze per artifact and explains a disabled button", async () => {
    mockWorld({
      artifacts: [artifact(1), artifact(2, { filename: "scan.pdf", parse_status: "empty", section_count: 0 })],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const rows = await screen.findAllByTestId("mapping-artifact-row");
    expect(within(rows[0]).getByRole("button", { name: "Analyze" })).toBeEnabled();
    const disabled = within(rows[1]).getByRole("button", { name: "Analyze" });
    expect(disabled).toBeDisabled();
    expect(screen.getByTitle("Analysis needs extracted text.")).toBeVisible();
  });

  it("creates a run on Analyze and shows the in-flight chip with section progress", async () => {
    const user = userEvent.setup();
    const world = mockWorld({ artifacts: [artifact(1)] });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    await user.click(await screen.findByRole("button", { name: "Analyze" }));
    expect(world.calls.filter((c) => c.cmd === "create_artifact_analysis_run")).toEqual([
      { cmd: "create_artifact_analysis_run", args: { artifactId: ARTIFACT_1 } },
    ]);
    const chip = await screen.findByTestId("run-chip");
    expect(chip).toHaveTextContent("Queued");
    expect(chip).toHaveTextContent("0/2 sections");
    expect(within(chip).getByRole("button", { name: "Cancel" })).toBeVisible();
  });

  it("polls an in-flight run to a terminal badge and then stops", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const world = mockWorld({
      artifacts: [artifact(1)],
      runs: {
        [ARTIFACT_1]: [
          run(RUN_C, "running", {
            section_results: [
              sectionResult(1),
              sectionResult(2, { outcome: "pending", started_at: null, completed_at: null }),
            ],
          }),
        ],
      },
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const chip = await screen.findByTestId("run-chip");
    expect(chip).toHaveTextContent("Running");
    expect(chip).toHaveTextContent("1/2 sections");

    world.runs[ARTIFACT_1][0] = run(RUN_C, "succeeded");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1600);
    });
    expect(await screen.findByTestId("terminal-run")).toHaveTextContent("Succeeded");
    expect(screen.queryByTestId("run-chip")).toBeNull();

    const runListCalls = world.calls.filter((c) => c.cmd === "list_artifact_analysis_runs").length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(world.calls.filter((c) => c.cmd === "list_artifact_analysis_runs").length).toBe(runListCalls);
  });

  it("requests cancellation and shows the terminal state with fixed wording", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const world = mockWorld({
      artifacts: [artifact(1)],
      runs: { [ARTIFACT_1]: [run(RUN_C, "running")] },
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const chip = await screen.findByTestId("run-chip");
    await user.click(within(chip).getByRole("button", { name: "Cancel" }));
    expect(world.calls.filter((c) => c.cmd === "cancel_analysis_run")).toEqual([
      { cmd: "cancel_analysis_run", args: { runId: RUN_C } },
    ]);
    const terminal = await screen.findByTestId("terminal-run");
    expect(terminal).toHaveTextContent("Cancelled");
    expect(terminal).toHaveTextContent("Cancelled by the analyst.");
    expect(terminal).toHaveTextContent("No candidates");
  });

  it("lists terminal runs newest-first with badges, stop reason, and candidate count", async () => {
    mockWorld({
      artifacts: [artifact(1)],
      runs: {
        [ARTIFACT_1]: [
          run(RUN_B, "succeeded"),
          run(RUN_A, "failed", { stop_reason: "coordinator_error" }),
        ],
      },
      candidates: [
        candidate(1, { analysis_run_id: RUN_B }),
        candidate(2, { analysis_run_id: RUN_B, control_identifier: "AC-6" }),
        candidate(3, { analysis_run_id: RUN_A, control_identifier: "AU-6" }),
      ],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const terminals = await screen.findAllByTestId("terminal-run");
    expect(terminals).toHaveLength(2);
    // Newest first (the service's list order).
    expect(within(terminals[0]).getByText("Succeeded")).toBeVisible();
    expect(within(terminals[0]).getByTestId("run-candidate-count")).toHaveTextContent("2 candidates");
    expect(within(terminals[1]).getByText("Failed")).toBeVisible();
    expect(within(terminals[1]).getByText("The analysis coordinator reported an internal error.")).toBeVisible();
    expect(within(terminals[1]).getByTestId("run-candidate-count")).toHaveTextContent("1 candidate");
  });

  it("shows fixed per-section failure wording for failed sections", async () => {
    mockWorld({
      artifacts: [artifact(1)],
      runs: {
        [ARTIFACT_1]: [
          run(RUN_B, "partially_succeeded", {
            section_results: [
              sectionResult(1),
              sectionResult(2, { outcome: "failed", failure_category: "context_too_small" }),
            ],
          }),
        ],
      },
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const failure = await screen.findByTestId("section-failure");
    expect(failure).toHaveTextContent(
      "Section 2 — The model's context window is too small for this section.",
    );
  });

  it("supersedes through the dialog: D-021 copy, accepted replacements only", async () => {
    const user = userEvent.setup();
    const world = mockWorld({
      artifacts: [artifact(1)],
      runs: {
        [ARTIFACT_1]: [
          run(RUN_B, "succeeded"),
          run(RUN_A, "succeeded"),
          run(RUN_C, "failed", { stop_reason: "coordinator_error" }),
        ],
      },
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const terminals = await screen.findAllByTestId("terminal-run");
    // The affordance sits on the older successful run; the dialog selects
    // its replacement.
    await user.click(within(terminals[1]).getByRole("button", { name: "Supersede…" }));

    const dialog = screen.getByTestId("supersede-dialog");
    expect(within(dialog).getByText(SUPERSEDE_COPY)).toBeVisible();
    const select = within(dialog).getByRole("combobox", { name: "Replacement run" });
    const options = Array.from(select.querySelectorAll("option")).map((o) => o.textContent);
    // The failed run and the run being superseded are never offered.
    expect(options).toEqual(["Choose the replacement run…", `Run ${RUN_B.slice(0, 8)} · Succeeded`]);
    expect(within(dialog).getByRole("button", { name: "Supersede run" })).toBeDisabled();

    await user.selectOptions(select, RUN_B);
    await user.click(within(dialog).getByRole("button", { name: "Supersede run" }));
    await waitFor(() => {
      expect(world.calls.filter((c) => c.cmd === "supersede_analysis_run")).toEqual([
        { cmd: "supersede_analysis_run", args: { runId: RUN_A, supersededByAnalysisRunId: RUN_B } },
      ]);
    });
    expect(screen.queryByTestId("supersede-dialog")).toBeNull();
    // The superseded run's line now names its successor.
    expect(await screen.findByText(`Superseded by run ${RUN_B.slice(0, 8)}`)).toBeVisible();
  });

  it("closes the supersede dialog without sending anything on cancel", async () => {
    const user = userEvent.setup();
    const world = mockWorld({
      artifacts: [artifact(1)],
      runs: { [ARTIFACT_1]: [run(RUN_B, "succeeded"), run(RUN_A, "succeeded")] },
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const terminals = await screen.findAllByTestId("terminal-run");
    await user.click(within(terminals[1]).getByRole("button", { name: "Supersede…" }));
    await user.click(within(screen.getByTestId("supersede-dialog")).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByTestId("supersede-dialog")).toBeNull();
    expect(world.calls.filter((c) => c.cmd === "supersede_analysis_run")).toHaveLength(0);
  });

  it("marks an already-superseded run instead of offering another supersede", async () => {
    mockWorld({
      artifacts: [artifact(1)],
      runs: {
        [ARTIFACT_1]: [
          run(RUN_A, "succeeded", { superseded_by_analysis_run_id: RUN_B }),
          run(RUN_B, "succeeded"),
        ],
      },
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const terminals = await screen.findAllByTestId("terminal-run");
    expect(within(terminals[0]).getByText(`Superseded by run ${RUN_B.slice(0, 8)}`)).toBeVisible();
    expect(within(terminals[0]).queryByRole("button", { name: "Supersede…" })).toBeNull();
  });

  it("surfaces a rejected create through the service-error path", async () => {
    const user = userEvent.setup();
    mockWorld({ artifacts: [artifact(1)] }, (cmd) => {
      if (cmd === "create_artifact_analysis_run") {
        throw {
          kind: "api_error",
          status: 409,
          code: "analysis_model_not_ready",
          message: "Start a generation model, then run analysis.",
          fields: [],
        };
      }
      return undefined;
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    await user.click(await screen.findByRole("button", { name: "Analyze" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Start a generation model, then run analysis.",
    );
  });

  it("surfaces a failed panel load through the service-error path", async () => {
    mockWorld({}, (cmd) => {
      if (cmd === "list_artifacts") {
        throw { kind: "request_failed" };
      }
      return undefined;
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The local service stopped responding. Restart ControlGauge to reconnect.",
    );
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });
});

// --- Candidate review (§9.3) ----------------------------------------------------

describe("candidate review list", () => {
  function reviewWorld(): World {
    return mockWorld({
      artifacts: [artifact(1), artifact(2, { filename: "other.csv" })],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
      candidates: [
        candidate(1, {
          relationship_type: "SUPPORTS",
          confidence: 0.91,
          current_decision: null,
        }),
        candidate(2, {
          source: "analyst_manual",
          analysis_run_id: null,
          run_status: null,
          confidence: null,
          reasoning_summary: null,
          retrieval_method: null,
          control_identifier: "AC-6",
          control_title: "Least privilege",
          relationship_type: "REFERENCES",
          current_decision: { status: "approved", revision: 2, decided_at: "2026-12-01T11:00:00Z" },
        }),
      ],
    });
  }

  it("renders relationship, confidence, decision, run linkage, and the standing captions", async () => {
    reviewWorld();
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const rows = await screen.findAllByTestId("candidate-row");

    expect(within(rows[0]).getByTestId("candidate-identifier")).toHaveTextContent("AC-2");
    expect(within(rows[0]).getByText("Access enforcement")).toBeVisible();
    expect(within(rows[0]).getByText("Supports")).toBeVisible();
    // The confidence display with its fixed qualifier, plus the run linkage.
    expect(within(rows[0]).getByTestId("candidate-meta")).toHaveTextContent(
      "confidence 0.91 (model-reported)",
    );
    expect(within(rows[0]).getByTestId("candidate-meta")).toHaveTextContent(
      `Run ${RUN_A.slice(0, 8)} · Succeeded`,
    );
    expect(within(rows[0]).getByText("Needs review")).toBeVisible();

    expect(within(rows[1]).getByTestId("candidate-identifier")).toHaveTextContent("AC-6");
    expect(within(rows[1]).getByText("References")).toBeVisible();
    expect(within(rows[1]).queryByText(/model-reported/)).toBeNull();
    expect(within(rows[1]).getByText("Approved")).toBeVisible();
    expect(within(rows[1]).getByText("Analyst-added")).toBeVisible();

    expect(screen.getByText(CAPTION_AUTHORITY)).toBeVisible();
    expect(screen.getByText(CAPTION_CONFIDENCE)).toBeVisible();
  });

  it("sorts needs-review first then newest, and filters by decision and artifact", async () => {
    const user = userEvent.setup();
    mockWorld({
      artifacts: [artifact(1), artifact(2, { filename: "other.csv" })],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
      candidates: [
        candidate(1, {
          control_identifier: "AC-2",
          current_decision: { status: "approved", revision: 1, decided_at: "2026-12-01T10:00:00Z" },
          created_at: "2026-12-01T10:00:00Z",
          artifact_id: ARTIFACT_2,
        }),
        candidate(2, {
          control_identifier: "AC-6",
          current_decision: { status: "needs_review", revision: 1, decided_at: "2026-12-01T10:02:00Z" },
          created_at: "2026-12-01T10:02:00Z",
        }),
        candidate(3, {
          control_identifier: "AC-8",
          current_decision: { status: "approved", revision: 1, decided_at: "2026-12-01T10:04:00Z" },
          created_at: "2026-12-01T10:04:00Z",
        }),
        candidate(4, { control_identifier: "AU-6", created_at: "2026-12-01T09:00:00Z" }),
      ],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const identifiers = () =>
      screen
        .getAllByTestId("candidate-row")
        .map((row) => within(row).getByTestId("candidate-identifier").textContent);
    // Needs-review first (explicit and by-absence), then created_at DESC.
    await screen.findAllByTestId("candidate-row");
    expect(identifiers()).toEqual(["AC-6", "AU-6", "AC-8", "AC-2"]);

    await user.selectOptions(screen.getByRole("combobox", { name: "Filter by decision" }), "approved");
    expect(identifiers()).toEqual(["AC-8", "AC-2"]);

    await user.selectOptions(screen.getByRole("combobox", { name: "Filter by decision" }), "");
    await user.selectOptions(screen.getByRole("combobox", { name: "Filter by artifact" }), ARTIFACT_2);
    expect(identifiers()).toEqual(["AC-2"]);
  });

  it("shows the evidence-type badge with the evidence UI's display name", async () => {
    mockWorld({
      artifacts: [artifact(1, { classification: "policy" })],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
      candidates: [candidate(1)],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const rows = await screen.findAllByTestId("candidate-row");
    expect(within(rows[0]).getByTestId("candidate-classification")).toHaveTextContent("Policy");
  });

  it("shows Unclassified for an artifact with no stored classification", async () => {
    mockWorld({
      artifacts: [artifact(1, { classification: null })],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
      candidates: [candidate(1)],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const rows = await screen.findAllByTestId("candidate-row");
    expect(within(rows[0]).getByTestId("candidate-classification")).toHaveTextContent(
      "Unclassified",
    );
  });

  it("repeats the evidence-type badge in the review detail header", async () => {
    const user = userEvent.setup();
    mockWorld({
      artifacts: [artifact(1, { classification: "policy" })],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
      candidates: [candidate(1)],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    await screen.findAllByTestId("candidate-row");
    await user.click(screen.getByRole("button", { name: "Review" }));
    expect(screen.getByTestId("candidate-detail-header")).toHaveTextContent("Policy");
  });

  it("filters candidates by evidence type and lists only present types", async () => {
    const user = userEvent.setup();
    const unclassified = artifact(3, { filename: "unclassified.txt", classification: null });
    mockWorld({
      artifacts: [
        artifact(1, { classification: "policy" }),
        artifact(2, { filename: "scan.csv", classification: "log" }),
        unclassified,
      ],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
      candidates: [
        candidate(1, { control_identifier: "AC-2" }),
        candidate(2, { control_identifier: "AC-6", artifact_id: ARTIFACT_2 }),
        candidate(3, { control_identifier: "AC-8", artifact_id: unclassified.id }),
      ],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const identifiers = () =>
      screen
        .getAllByTestId("candidate-row")
        .map((row) => within(row).getByTestId("candidate-identifier").textContent);
    await screen.findAllByTestId("candidate-row");

    const typeSelect = screen.getByRole(
      "combobox",
      { name: "Filter by evidence type" },
    ) as HTMLSelectElement;
    const optionLabels = [...typeSelect.options].map((option) => option.textContent);
    // Only the types present among the listed candidates' artifacts.
    expect(optionLabels).toEqual(["All", "Policy", "Log", "Unclassified"]);

    await user.selectOptions(typeSelect, "policy");
    expect(identifiers()).toEqual(["AC-2"]);

    await user.selectOptions(typeSelect, "unclassified");
    expect(identifiers()).toEqual(["AC-8"]);

    // Back to All restores the full list.
    await user.selectOptions(typeSelect, "");
    expect(identifiers()).toEqual(["AC-2", "AC-6", "AC-8"]);

    // A filter combination that yields nothing says so plainly, naming
    // the evidence type.
    await user.selectOptions(screen.getByRole("combobox", { name: "Filter by artifact" }), ARTIFACT_1);
    await user.selectOptions(typeSelect, "log");
    expect(screen.getByText("No candidates from Log evidence.")).toBeInTheDocument();
  });

  it("renders reasoning and cited sections as inert text", async () => {
    const user = userEvent.setup();
    const world = mockWorld(
      {
        artifacts: [artifact(1)],
        runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
        candidates: [
          candidate(1, {
            reasoning_summary:
              '<script>window.stole=1</script> The section describes access enforcement.',
          }),
        ],
        details: {
          [candidate(1).id]: [
            { artifact_section_id: "66666666-6666-4666-8666-000000000001", locator: "page 1 <img src=x onerror=alert(1)>" },
          ],
        },
      },
    );
    const { container } = render(<MappingsPanel assessmentId={ASSESSMENT} />);
    await user.click(within(await screen.findByTestId("candidate-row")).getByRole("button", { name: "Review" }));

    expect(world.calls.filter((c) => c.cmd === "get_mapping_candidate")).toEqual([
      { cmd: "get_mapping_candidate", args: { candidateId: candidate(1).id } },
    ]);
    const detail = await screen.findByTestId("candidate-detail");
    // The reasoning is one inert text node — never interpreted as markup.
    expect(
      within(detail).getByText("<script>window.stole=1</script> The section describes access enforcement."),
    ).toBeVisible();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    // The citation is the blockquoted plain-text locator.
    expect(within(detail).getByText("page 1 <img src=x onerror=alert(1)>")).toBeVisible();
    // The §9.3 provenance line, joined against the artifact's run list.
    expect(within(detail).getByTestId("run-provenance")).toHaveTextContent(
      `Run ${RUN_A.slice(0, 8)} · model Fixture Model 7B · local model · framework 1.1.1 · prompt v1 · retrieval hybrid · top-8`,
    );
  });

  it("shows the standing Older analysis flag with the D-021 copy", async () => {
    const user = userEvent.setup();
    mockWorld({
      artifacts: [artifact(1)],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded", { superseded_by_analysis_run_id: RUN_B })] },
      candidates: [candidate(1, { run_superseded: true })],
    });
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    await user.click(within(await screen.findByTestId("candidate-row")).getByRole("button", { name: "Review" }));
    const flag = await screen.findByTestId("older-analysis-flag");
    expect(flag).toHaveTextContent("Older analysis");
    expect(flag).toHaveTextContent(OLDER_ANALYSIS_COPY);
  });
});

// --- Decision flow (§9.5) --------------------------------------------------------

describe("decision flow", () => {
  async function openDecisionForm() {
    const user = userEvent.setup();
    render(<MappingsPanel assessmentId={ASSESSMENT} />);
    await user.click(within(await screen.findByTestId("candidate-row")).getByRole("button", { name: "Review" }));
    return user;
  }

  it("records a decision with the current revision, notes, and live counter", async () => {
    const world = mockWorld({
      artifacts: [artifact(1)],
      runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
      candidates: [candidate(1)],
    });
    const user = await openDecisionForm();
    const form = await screen.findByTestId("decision-form");
    expect(within(form).getByTestId("decision-current")).toHaveTextContent(
      "Current status: Needs review (revision 0)",
    );

    await user.type(within(form).getByLabelText("Notes (optional)"), "Confirmed in policy.");
    expect(within(form).getByText("20 / 2000")).toBeVisible();
    await user.click(within(form).getByRole("button", { name: "Approve" }));

    await waitFor(() => {
      expect(world.calls.filter((c) => c.cmd === "decide_mapping_candidate")).toEqual([
        {
          cmd: "decide_mapping_candidate",
          args: {
            candidateId: candidate(1).id,
            status: "approved",
            notes: "Confirmed in policy.",
            expectedRevision: 0,
          },
        },
      ]);
    });
    // The badge follows the recorded decision after the refresh.
    const row = screen.getByTestId("candidate-row");
    expect(within(row).getByText("Approved")).toBeVisible();
    expect(within(screen.getByTestId("decision-form")).getByTestId("decision-current")).toHaveTextContent(
      "Current status: Approved (revision 1)",
    );
  });

  it("on a revision conflict it refetches, informs, and never resubmits silently", async () => {
    let decideCalls = 0;
    const world = mockWorld(
      {
        artifacts: [artifact(1)],
        runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
        candidates: [candidate(1)],
      },
      (cmd, args, w) => {
        if (cmd === "decide_mapping_candidate") {
          decideCalls += 1;
          if (decideCalls === 1) {
            // Another analyst decided first, between our read and write.
            const target = w.candidates.find((c) => c.id === args.candidateId);
            if (target) {
              target.current_decision = {
                status: "rejected",
                revision: 3,
                decided_at: "2026-12-01T11:30:00Z",
              };
            }
            throw {
              kind: "api_error",
              status: 409,
              code: "decision_revision_conflict",
              message: "The mapping was decided by someone else.",
              fields: [],
            };
          }
          return undefined; // fall through to the default success path
        }
        return undefined;
      },
    );
    const user = await openDecisionForm();
    const form = await screen.findByTestId("decision-form");
    await user.click(within(form).getByRole("button", { name: "Approve" }));

    expect(await screen.findByTestId("decision-conflict")).toHaveTextContent(REVISION_CONFLICT_COPY);
    // The refetch adopted the current state; nothing was overwritten and no
    // second write was sent.
    expect(within(form).getByTestId("decision-current")).toHaveTextContent(
      "Current status: Rejected (revision 3)",
    );
    expect(decideCalls).toBe(1);
    expect(world.calls.filter((c) => c.cmd === "get_mapping_candidate")).toHaveLength(2);

    // The analyst's draft survives; resubmitting carries the fresh revision.
    await user.click(within(form).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decideCalls).toBe(2));
    expect(world.calls.filter((c) => c.cmd === "decide_mapping_candidate")[1]).toEqual({
      cmd: "decide_mapping_candidate",
      args: {
        candidateId: candidate(1).id,
        status: "approved",
        notes: null,
        expectedRevision: 3,
      },
    });
  });

  it("surfaces a non-conflict decision error through describeServiceError", async () => {
    mockWorld(
      {
        artifacts: [artifact(1)],
        runs: { [ARTIFACT_1]: [run(RUN_A, "succeeded")] },
        candidates: [candidate(1)],
      },
      (cmd) => {
        if (cmd === "decide_mapping_candidate") {
          throw {
            kind: "api_error",
            status: 422,
            code: "decision_notes_invalid",
            message: "Notes are too long.",
            fields: [],
          };
        }
        return undefined;
      },
    );
    const user = await openDecisionForm();
    const form = await screen.findByTestId("decision-form");
    await user.click(within(form).getByRole("button", { name: "Reject" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Notes are too long.");
  });
});

// --- Coverage signals (§9.4) ------------------------------------------------------

describe("coverage signals", () => {
  it("keeps every true signal badge on its row, enhancements nested, with no sufficiency language", async () => {
    mockWorld({
      artifacts: [artifact(1)],
      coverage: [
        coverageRow(1, {
          control_identifier: "AC-2",
          support_present: true,
          confirmed_conflict: true,
        }),
        coverageRow(11, {
          control_id: "88888888-8888-4888-8888-000000000001",
          control_identifier: "AC-2",
          enhancement_id: "99999999-9999-4999-8999-000000000011",
          enhancement_identifier: "AC-2(1)",
          review_pending: true,
        }),
        coverageRow(2, {
          control_id: "88888888-8888-4888-8888-000000000002",
          control_identifier: "AC-6",
          analysis_incomplete: true,
        }),
      ],
    });
    const { container } = render(<MappingsPanel assessmentId={ASSESSMENT} />);
    const rows = await screen.findAllByTestId("coverage-row");
    expect(rows).toHaveLength(3);
    // D-019 coexistence: both badges on the control row at once.
    expect(within(rows[0]).getByTestId("coverage-identifier")).toHaveTextContent("AC-2");
    expect(within(rows[0]).getByText("Support present")).toBeVisible();
    expect(within(rows[0]).getByText("Confirmed conflict")).toBeVisible();
    // The enhancement is nested under its parent and keeps its own signals.
    expect(within(rows[1]).getByTestId("coverage-identifier")).toHaveTextContent("AC-2(1)");
    expect(within(rows[1]).getByText("Review pending")).toBeVisible();
    expect(within(rows[2]).getByTestId("coverage-identifier")).toHaveTextContent("AC-6");
    expect(within(rows[2]).getByText("Analysis incomplete")).toBeVisible();
    const controlGroup = rows[0].closest("li");
    expect(controlGroup?.contains(rows[1])).toBe(true);
    expect(controlGroup?.contains(rows[2])).toBe(false);
    // No aggregate verdict, no "coverage %", no sufficiency language.
    expect(container.textContent).not.toMatch(/sufficien|%|overall/i);
  });
});

// --- Fixed wording (§9.2/§9.3 via mappingText) -------------------------------------

describe("mapping wording", () => {
  it("gives every stop reason a fixed message and never renders a code raw", () => {
    for (const reason of ANALYSIS_STOP_REASONS) {
      expect(describeStopReason(reason)).not.toBe("The run stopped before completing.");
      expect(describeStopReason(reason)).not.toContain(reason);
    }
    expect(describeStopReason("some_new_code")).toBe("The run stopped before completing.");
    expect(describeStopReason(null)).toBeNull();
  });

  it("gives every failure category a fixed message and never renders a code raw", () => {
    for (const category of ANALYSIS_FAILURE_CATEGORIES) {
      expect(describeFailureCategory(category)).not.toBe("The section could not be analyzed.");
      expect(describeFailureCategory(category)).not.toContain(category);
    }
    expect(describeFailureCategory("some_new_code")).toBe("The section could not be analyzed.");
    expect(describeFailureCategory(null)).toBe("The section could not be analyzed.");
  });

  it("maps the closed display vocabularies completely", () => {
    expect(Object.keys(ANALYSIS_STATUS_LABELS)).toHaveLength(7);
    expect(Object.values(ANALYSIS_STATUS_LABELS)).toEqual([
      "Queued",
      "Running",
      "Succeeded",
      "Partial",
      "Failed",
      "Cancelled",
      "Interrupted",
    ]);
    expect(Object.keys(DECISION_STATUS_LABELS)).toHaveLength(3);
    expect(Object.values(DECISION_STATUS_LABELS)).toEqual(["Approved", "Rejected", "Needs review"]);
    expect(Object.keys(RELATIONSHIP_LABELS)).toHaveLength(4);
    expect(Object.values(RELATIONSHIP_LABELS)).toEqual([
      "Supports",
      "Partially supports",
      "References",
      "Conflicts with",
    ]);
  });

  it("renders the model-reported confidence verbatim with its fixed qualifier", () => {
    expect(confidenceText(0.91)).toBe("confidence 0.91 (model-reported)");
    expect(confidenceText(0)).toBe("confidence 0 (model-reported)");
    expect(confidenceText(null)).toBeNull();
    expect(DECISION_NOTES_MAX).toBe(2000);
  });
});
