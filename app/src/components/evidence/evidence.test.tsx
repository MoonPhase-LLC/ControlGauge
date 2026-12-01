import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Artifact, ClassificationAttempt, ParseStatus } from "@/service/types";
import { EvidencePanel } from "./EvidencePanel";
import { CLASSIFICATION_OPTIONS, describeDetail, hasAcceptedExtension } from "./evidenceText";

// Sprint 4 evidence panel over Tauri's IPC mock. The real Rust/Python path
// (including the parser sandbox) is covered by `cargo test` and pytest.

const ASSESSMENT = "11111111-1111-4111-8111-000000000001";
const LIMITS = {
  max_file_bytes: 50 * 1024 * 1024,
  max_files_per_batch: 50,
  max_artifacts_per_assessment: 1000,
  max_assessment_bytes: 2 * 1024 * 1024 * 1024,
};

function artifact(n: number, filename: string, status: ParseStatus, extra: Partial<Artifact> = {}): Artifact {
  return {
    id: `22222222-2222-4222-8222-${String(n).padStart(12, "0")}`,
    assessment_id: ASSESSMENT,
    filename,
    sha256: "0".repeat(64),
    size_bytes: 1234,
    format: filename.split(".").pop() ?? "txt",
    mime_type: "text/plain",
    parse_status: status,
    parse_detail: null,
    parser_version: status === "pending" ? null : "cg-parsers/1",
    section_count: status === "parsed" ? 2 : 0,
    uploaded_at: "2026-11-05T10:00:00Z",
    parsed_at: null,
    classification: null,
    classification_source: null,
    ...extra,
  };
}

function mockEvidence(
  initial: Artifact[] = [],
  extra?: (cmd: string, args: unknown) => unknown,
) {
  const artifacts = [...initial];
  const calls: { cmd: string; args: unknown }[] = [];
  const uploads: Uint8Array[] = [];
  let duplicateNext = false;
  mockIPC((cmd, args) => {
    calls.push({ cmd, args });
    if (cmd === "list_artifacts") {
      return {
        artifacts,
        total: artifacts.length,
        total_bytes: artifacts.reduce((n, a) => n + a.size_bytes, 0),
        limit: 200,
        offset: 0,
        limits: LIMITS,
      };
    }
    if (cmd === "upload_evidence") {
      uploads.push(args as unknown as Uint8Array);
      if (duplicateNext) {
        duplicateNext = false;
        return { artifact: artifacts[0], duplicate: true };
      }
      const created = artifact(artifacts.length + 1, `upload-${artifacts.length + 1}.txt`, "pending");
      artifacts.unshift(created);
      return { artifact: created, duplicate: false };
    }
    if (cmd === "list_artifact_sections") {
      return {
        artifact_id: (args as { id: string }).id,
        sections: [
          { id: "s1", sequence_index: 0, locator: "page 1", content: "<img src=x onerror=alert(1)> policy text" },
          { id: "s2", sequence_index: 1, locator: "page 2", content: "Second page" },
        ],
        total: 2,
        limit: 20,
        offset: 0,
      };
    }
    if (extra) {
      const result = extra(cmd, args);
      if (result !== undefined) return result;
    }
    throw new Error(`unexpected command ${cmd}`);
  });
  return {
    artifacts,
    calls,
    uploads,
    duplicateNext() {
      duplicateNext = true;
    },
  };
}

afterEach(() => {
  clearMocks();
  vi.useRealTimers();
});

function file(name: string, content = "text", size?: number) {
  const f = new File([content], name, { type: "text/plain" });
  if (size !== undefined) Object.defineProperty(f, "size", { value: size });
  return f;
}

describe("evidence panel", () => {
  it("shows an empty state and the limits", async () => {
    mockEvidence();
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    expect(await screen.findByText("No evidence has been uploaded to this assessment yet.")).toBeVisible();
    expect(screen.getByText(/up to 50 MB each and 50 files at a time/)).toBeVisible();
  });

  it("lists every ingestion outcome with plain-language status", async () => {
    mockEvidence([
      artifact(1, "policy.pdf", "parsed"),
      artifact(2, "scan.pdf", "empty"),
      artifact(3, "locked.pdf", "unsupported_format", { parse_detail: "encrypted" }),
      artifact(4, "bomb.docx", "failed", { parse_detail: "archive_limit" }),
      artifact(5, "big.csv", "partial", { parse_detail: "row_limit", section_count: 9 }),
    ]);
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    const rows = await screen.findAllByTestId("artifact-row");
    expect(rows).toHaveLength(5);
    expect(within(rows[0]).getByText("Text extracted")).toBeVisible();
    expect(within(rows[1]).getByText("No text found")).toBeVisible();
    expect(within(rows[1]).getByText(/scanned image/)).toBeVisible();
    expect(within(rows[2]).getByText("Unsupported file")).toBeVisible();
    expect(within(rows[2]).getByText("The file is password-protected.")).toBeVisible();
    expect(within(rows[3]).getByText("Extraction failed")).toBeVisible();
    expect(within(rows[3]).getByText(/decompression bomb/)).toBeVisible();
    expect(within(rows[4]).getByText("Partly extracted")).toBeVisible();
  });

  it("uploads selected files one by one and flags a duplicate", async () => {
    const ipc = mockEvidence();
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    await screen.findByText(/No evidence/);
    const input = screen.getByTestId("evidence-input");
    fireEvent.change(input, { target: { files: [file("a.txt", "alpha"), file("b.txt", "beta")] } });
    await waitFor(() => expect(ipc.uploads).toHaveLength(2));
    expect(new TextDecoder().decode(ipc.uploads[0])).toBe("alpha");
    expect(await screen.findAllByText("Uploaded")).toHaveLength(2);
    expect(await screen.findAllByTestId("artifact-row")).toHaveLength(2);

    ipc.duplicateNext();
    fireEvent.change(input, { target: { files: [file("copy.txt", "alpha")] } });
    expect(await screen.findByText(/Already uploaded/)).toBeVisible();
    expect(screen.getByText(/Not processed again/)).toBeVisible();
  });

  it("refuses oversized, unsupported and too-many files before uploading", async () => {
    const ipc = mockEvidence();
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    await screen.findByText(/No evidence/);
    const input = screen.getByTestId("evidence-input");

    const many = Array.from({ length: 51 }, (_, i) => file(`${i}.txt`));
    fireEvent.change(input, { target: { files: many } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Select at most 50 files at a time. 51 were selected.");

    fireEvent.change(input, {
      target: { files: [file("huge.pdf", "x", 50 * 1024 * 1024 + 1), file("tool.exe", "MZ")] },
    });
    expect(await screen.findByText(/Larger than the 50 MB limit/)).toBeVisible();
    expect(screen.getByText(/Only PDF, DOCX, TXT and CSV/)).toBeVisible();
    expect(ipc.uploads).toHaveLength(0);
  });

  it("shows an upload error from the service plainly", async () => {
    mockEvidence();
    mockIPC((cmd) => {
      if (cmd === "list_artifacts") {
        return { artifacts: [], total: 0, total_bytes: 0, limit: 200, offset: 0, limits: LIMITS };
      }
      if (cmd === "upload_evidence") {
        throw {
          kind: "api_error",
          status: 415,
          code: "file_type_mismatch",
          message: "The file content does not match its file type.",
          fields: [],
        };
      }
      throw new Error(cmd);
    });
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    await screen.findByText(/No evidence/);
    fireEvent.change(screen.getByTestId("evidence-input"), { target: { files: [file("fake.pdf")] } });
    expect(await screen.findByText(/does not match its file type/)).toBeVisible();
  });

  it("polls while files are being processed and stops after", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const ipc = mockEvidence([artifact(1, "policy.pdf", "parsing")]);
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    expect(await screen.findByText("Extracting text")).toBeVisible();
    ipc.artifacts[0] = { ...ipc.artifacts[0], parse_status: "parsed", section_count: 2 };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1600);
    });
    expect(await screen.findByText("Text extracted")).toBeVisible();
    const listCalls = ipc.calls.filter((c) => c.cmd === "list_artifacts").length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(ipc.calls.filter((c) => c.cmd === "list_artifacts").length).toBe(listCalls);
  });

  it("renders extracted text as inert text", async () => {
    mockEvidence([artifact(1, "<b>policy</b>.pdf", "parsed")]);
    const user = userEvent.setup();
    const { container } = render(<EvidencePanel assessmentId={ASSESSMENT} />);
    expect(await screen.findByText("<b>policy</b>.pdf")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "View text" }));
    expect(await screen.findByText("<img src=x onerror=alert(1)> policy text")).toBeVisible();
    expect(screen.getByText("page 1")).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
  });
});

describe("evidence wording", () => {
  it("never shows an unknown detail code raw", () => {
    expect(describeDetail("failed", "some_new_code")).toBe("The file could not be processed.");
    expect(describeDetail("parsed", null)).toBeNull();
  });

  it("accepts only the supported extensions", () => {
    expect(hasAcceptedExtension("Policy.PDF")).toBe(true);
    expect(hasAcceptedExtension(".pdf")).toBe(false);
    expect(hasAcceptedExtension("x.pdf.exe")).toBe(false);
  });
});

// --- Sprint 7 classification UI (S7_SPEC §4) ----------------------------------

const ARTIFACT_1 = "22222222-2222-4222-8222-000000000001";

function classificationAttempt(
  n: number,
  overrides: Partial<ClassificationAttempt> = {},
): ClassificationAttempt {
  return {
    id: `ac-${n}`,
    artifact_id: ARTIFACT_1,
    source: "ai",
    outcome: "succeeded",
    label: "policy",
    rationale: "The document states it establishes the access control policy.",
    evidence: [{ quote: "access control policy", section_id: "s1", locator: "page 1" }],
    model_provider: "local_model",
    model_id: "mf-1",
    model_display_name: "Test 7B",
    model_version: "b12480",
    model_digest: "b".repeat(64),
    prompt_template_version: "1",
    input_chars: 120,
    validation_outcome: "passed",
    failure_category: null,
    attempt: n,
    created_at: "2026-11-30T10:00:00Z",
    ...overrides,
  };
}

describe("classification badges", () => {
  it("shows each §4.2 state with an accessible label", async () => {
    mockEvidence([
      artifact(1, "new.txt", "parsed"),
      artifact(2, "scan.pdf", "empty"),
      artifact(3, "policy.pdf", "parsed", { classification: "policy", classification_source: "ai" }),
      artifact(4, "weird.txt", "parsed", { classification: "unknown", classification_source: "ai" }),
      artifact(5, "fixed.txt", "parsed", { classification: "report", classification_source: "analyst" }),
    ]);
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    const rows = await screen.findAllByTestId("artifact-row");

    // Unclassified with text: muted badge + Classify button.
    expect(within(rows[0]).getByRole("img", { name: "Not classified yet" })).toBeVisible();
    expect(within(rows[0]).getByRole("button", { name: "Classify" })).toBeVisible();
    // No text: no classification affordance at all.
    expect(within(rows[1]).queryByText("Unclassified")).toBeNull();
    expect(within(rows[1]).queryByRole("button", { name: "Classify" })).toBeNull();
    // AI-classified: label badge + AI tag.
    expect(within(rows[2]).getByRole("img", { name: "Classified as Policy by AI" })).toBeVisible();
    expect(within(rows[2]).getByText("AI")).toBeVisible();
    // AI unknown: amber needs-review wording, never a plain label.
    expect(
      within(rows[3]).getByRole("img", { name: "Classified as unknown by AI — needs review" }),
    ).toBeVisible();
    expect(within(rows[3]).getByText("Unknown — needs review")).toBeVisible();
    // Analyst-corrected: Corrected tag instead of AI.
    expect(within(rows[4]).getByRole("img", { name: "Classified as Report by the analyst" })).toBeVisible();
    expect(within(rows[4]).getByText("Corrected")).toBeVisible();
    // The correction affordance exists on every row regardless of parse status.
    expect(within(rows[1]).getByTestId("correct-classification")).toBeVisible();
  });

  it("renders a failed AI attempt as an inline failure + Retry, never as unknown", async () => {
    const ipc = mockEvidence([artifact(1, "new.txt", "parsed")], (cmd) => {
      if (cmd !== "classify_artifact") return;
      return classificationAttempt(1, {
        outcome: "failed",
        label: null,
        rationale: null,
        evidence: null,
        validation_outcome: null,
        failure_category: "model_not_ready",
      });
    });
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    const row = await screen.findByTestId("artifact-row");
    await userEvent.click(within(row).getByRole("button", { name: "Classify" }));
    expect(await screen.findByTestId("classification-failure")).toHaveTextContent(
      "Classification failed — The classification model is not running.",
    );
    // Still unclassified (the failure never mints a classification), with Retry.
    expect(within(row).getByRole("img", { name: "Not classified yet" })).toBeVisible();
    expect(within(row).getByRole("button", { name: "Retry" })).toBeVisible();
    expect(within(row).queryByText("Unknown — needs review")).toBeNull();
    expect(ipc.calls.filter((c) => c.cmd === "classify_artifact")).toHaveLength(1);
  });
});

describe("correction form", () => {
  it("mirrors the taxonomy in the select, binds the rationale, and saves", async () => {
    const saved: Record<string, unknown>[] = [];
    mockEvidence([artifact(1, "policy.pdf", "parsed")], (cmd, args) => {
      if (cmd === "correct_artifact_classification") {
        saved.push(args as Record<string, unknown>);
        return classificationAttempt(2, { source: "analyst", label: "procedure", rationale: "It is numbered steps." });
      }
      return undefined;
    });
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    const row = await screen.findByTestId("artifact-row");
    await userEvent.click(within(row).getByTestId("correct-classification"));

    const form = await screen.findByTestId("correction-form");
    // The select mirrors the closed taxonomy, in order, by display name
    // (plus the placeholder, since the artifact is unclassified).
    const options = within(form).getByRole("combobox");
    const names = Array.from(options.querySelectorAll("option")).map((o) => o.textContent);
    expect(names).toEqual([
      "Choose a document type…",
      "Policy",
      "Procedure",
      "Technical export",
      "Report",
      "Log",
      "Spreadsheet",
      "Unknown",
    ]);
    expect(CLASSIFICATION_OPTIONS).toHaveLength(7);

    await userEvent.selectOptions(options, "procedure");
    const note = within(form).getByLabelText("Note (optional)");
    await userEvent.type(note, "It is numbered steps.");
    expect(within(form).getByText("21 / 500")).toBeVisible();
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(saved).toHaveLength(1));
    // Invoke keys are camelCase; the rationale travels trimmed.
    expect(saved[0]).toMatchObject({ artifactId: ARTIFACT_1, label: "procedure", rationale: "It is numbered steps." });
  });

  it("surfaces a rejected correction through the service-error path", async () => {
    mockEvidence(
      [artifact(1, "policy.pdf", "parsed", { classification: "policy", classification_source: "ai" })],
      (cmd) => {
        if (cmd === "correct_artifact_classification") {
          throw {
            kind: "api_error",
            status: 422,
            code: "classification_label_invalid",
            message: "The classification label is not one of the allowed values.",
            fields: [],
          };
        }
        return undefined;
      },
    );
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    const row = await screen.findByTestId("artifact-row");
    await userEvent.click(within(row).getByTestId("correct-classification"));
    const form = await screen.findByTestId("correction-form");
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The classification label is not one of the allowed values.",
    );
  });
});

describe("classification detail", () => {
  it("renders the model line, evidence quotes as inert text, and the history", async () => {
    mockEvidence(
      [artifact(1, "policy.pdf", "parsed", { classification: "policy", classification_source: "ai" })],
      (cmd) => {
        if (cmd === "list_classification_history") {
          return {
            artifact_id: ARTIFACT_1,
            attempts: [
              classificationAttempt(2, {
                evidence: [{ quote: "<img src=x onerror=alert(1)> policy", section_id: "s1", locator: "page 1" }],
              }),
              classificationAttempt(1, {
                outcome: "failed",
                label: null,
                rationale: null,
                evidence: null,
                validation_outcome: null,
                failure_category: "request_timeout",
                model_display_name: "Test 7B",
              }),
            ],
          };
        }
        return undefined;
      },
    );
    const { container } = render(<EvidencePanel assessmentId={ASSESSMENT} />);
    const row = await screen.findByTestId("artifact-row");
    await userEvent.click(within(row).getByRole("button", { name: "View text" }));

    const detail = await screen.findByTestId("classification-detail");
    expect(within(detail).getByText(/Model: Test 7B · local model · b12480 · Validated/)).toBeVisible();
    expect(within(detail).getByText("Prompt template v1")).toBeVisible();
    // The quote is inert text: no element, just the escaped node.
    expect(
      within(detail).getByText("<img src=x onerror=alert(1)> policy"),
    ).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
    expect(within(detail).getByText("page 1")).toBeVisible();
    // Attempt history: newest first, the failure in fixed wording.
    expect(within(detail).getByText(/#2 · AI · Succeeded · Policy/)).toBeVisible();
    expect(within(detail).getByText(/#1 · AI · Failed — Classification took longer than the time limit/)).toBeVisible();
    // The standing compliance-separation caption.
    expect(
      within(detail).getByText(
        "Classification describes the document type only. It is not an assessment of compliance.",
      ),
    ).toBeVisible();
  });

  it("shows the AI-suggested line after an analyst correction differs", async () => {
    mockEvidence(
      [artifact(1, "fixed.txt", "parsed", { classification: "report", classification_source: "analyst" })],
      (cmd) => {
        if (cmd === "list_classification_history") {
          return {
            artifact_id: ARTIFACT_1,
            attempts: [
              classificationAttempt(2, { source: "analyst", label: "report", rationale: "It is a report.", evidence: null }),
              classificationAttempt(1, { label: "policy", rationale: "The document states it establishes the access control policy." }),
            ],
          };
        }
        return undefined;
      },
    );
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    const row = await screen.findByTestId("artifact-row");
    await userEvent.click(within(row).getByRole("button", { name: "View text" }));
    expect(await screen.findByTestId("ai-suggested")).toHaveTextContent("AI suggested: Policy");
  });
});

describe("batch classification", () => {
  it("classifies unclassified artifacts sequentially with mixed outcomes", async () => {
    const order: string[] = [];
    const ipc = mockEvidence(
      [artifact(1, "a.txt", "parsed"), artifact(2, "b.txt", "parsed"), artifact(3, "c.txt", "parsed")],
      (cmd, args) => {
        if (cmd === "classify_artifact") {
          const id = (args as { artifactId: string }).artifactId;
          order.push(id);
          if (id === ipc.artifacts[0].id) {
            ipc.artifacts[0] = { ...ipc.artifacts[0], classification: "policy", classification_source: "ai" };
            return classificationAttempt(1, { artifact_id: id, label: "policy" });
          }
          if (id === ipc.artifacts[1].id) {
            ipc.artifacts[1] = { ...ipc.artifacts[1], classification: "unknown", classification_source: "ai" };
            return classificationAttempt(1, {
              artifact_id: id,
              label: "unknown",
              evidence: [],
              rationale: "Not enough text.",
            });
          }
          return classificationAttempt(1, {
            artifact_id: id,
            outcome: "failed",
            label: null,
            rationale: null,
            evidence: null,
            validation_outcome: null,
            failure_category: "request_timeout",
          });
        }
        return undefined;
      },
    );
    render(<EvidencePanel assessmentId={ASSESSMENT} />);
    await userEvent.click(await screen.findByRole("button", { name: "Classify unclassified (3)" }));

    expect(
      await screen.findByTestId("batch-summary"),
    ).toHaveTextContent("Classified: 1 succeeded, 1 failed, 1 unknown");
    // Sequential: one artifact's POST resolves before the next starts.
    expect(order).toEqual([ipc.artifacts[0].id, ipc.artifacts[1].id, ipc.artifacts[2].id]);
    expect(ipc.calls.filter((c) => c.cmd === "classify_artifact")).toHaveLength(3);
    // The unknown row shows the amber needs-review badge afterwards.
    const rows = screen.getAllByTestId("artifact-row");
    expect(within(rows[1]).getByText("Unknown — needs review")).toBeVisible();
    expect(within(rows[2]).getByTestId("classification-failure")).toBeVisible();
  });
});
