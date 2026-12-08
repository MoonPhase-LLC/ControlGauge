"""S8-11-02 D5: the two context-profile benchmarks (PD-030) plus the
offline harness pins.

Six offline tests pin the harness itself (report schema, /proc child
scan, VmHWM parser, GPU-sampler absence tolerance, the TTFT formula, the
report writer). The two GATED tests run one benchmark per profile on the
real dev models — each starts ONE generation child at the profile's
context (embedding child unchanged, 2048), probes the worst-case Rev5
prompt through the production provider (whose ``account_prompt`` doubles
as the LIVE /tokenize + /apply-template verification evidence, R1), runs
one realistic artifact end-to-end, and writes a versioned JSON report to
``evaluation/mapping/benchmarks/`` (gitignored; evidence, not source).

Gate (module-import time, the S8-10 eval-runner pattern — ambient env is
read before ``_isolated_environment`` strips it): ``MODEL_ENV.ready`` AND
``CONTROLGAUGE_TEST_ALLOW_MAPPING_BENCH=1`` (a separate flag from the
eval runner: benchmarks need no verified manifest). Red or slow numbers
are valid outcomes — recorded, never tuned (the S7-09 owner directive);
the Q6 timeout verdict is a recorded owner finding, never asserted and
never a constant change.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service import storage
from controlgauge_service.analysis.coordinator import (
    EVALUATION_CALL_TIMEOUT_S,
    AnalysisCoordinator,
)
from controlgauge_service.analysis.prompt import (
    PROMPT_TEMPLATE_VERSION,
    SYSTEM_PROMPT,
    SuppliedTarget,
    render_user_prompt,
)
from controlgauge_service.analysis.schema import MAPPING_JSON_SCHEMA
from controlgauge_service.analysis.service import AnalysisRunService
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import (
    CHUNKER_VERSION,
    AnalysisRun,
    AnalysisRunSectionResult,
    ArtifactSection,
    ModelFile,
)
from controlgauge_service.model_runtime.config import (
    GENERATION_DEFAULT_CONTEXT_TOKENS,
    GENERATION_DEFAULT_MAX_OUTPUT_TOKENS,
    GENERATION_PROFILE_CONTEXT_TOKENS,
    EmbeddingServerConfig,
    GenerationServerConfig,
)
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import (
    PromptAccountingCapable,
    PromptTokenAccount,
)
from tests.conftest import EXPECTED_EMBEDDING_DIMENSIONS, MODEL_ENV
from tests.mapping_fixtures import load_artifacts, seed_dataset
from tests.test_mapping_prompt_capacity import (
    SECTION_TEXT,
    _snapshot_targets,
    _top8_targets,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_DIR = REPO_ROOT / "evaluation" / "mapping" / "benchmarks"

_BENCH_FLAG = "CONTROLGAUGE_TEST_ALLOW_MAPPING_BENCH"
_BENCH_ALLOWED = os.environ.get(_BENCH_FLAG) == "1"

_DISPLAY_NAME = "Dev models (mapping benchmark)"

#: The §4.8 synthetic digests (the integration-module seeding pattern).
_GENERATION_DIGEST = "3" * 64
_EMBEDDING_DIGEST = "4" * 64

_REALISTIC_FILE = "artifacts/realistic/account-provisioning-procedure.txt"

#: Structural run statuses only (never a quality assertion — the S7-09
#: directive applies verbatim to benchmarks).
_TERMINAL_RUN_STATUSES = frozenset({"succeeded", "partially_succeeded", "failed", "cancelled"})

HONESTY_SENTENCE = (
    "Development-box benchmark -- machine-specific and non-deterministic; "
    "not an acceptance threshold."
)


def _gate_reason(
    *, model_ready: bool = MODEL_ENV.ready, bench_allowed: bool = _BENCH_ALLOWED
) -> str:
    """The closed gate in evaluation order; empty string = may run. The
    gated tests' skip reason IS this string."""
    if not model_ready:
        return "real llama-server binary and/or dev models not configured"
    if not bench_allowed:
        return f"set {_BENCH_FLAG}=1 to run the mapping benchmarks"
    return ""


_GATE = _gate_reason()


# --- harness helpers (offline-pinned below) ----------------------------------------


def _child_pids(proc_root: Path = Path("/proc")) -> list[int]:
    """The current process's live child pids: the union of every task's
    ``children`` file under ``/proc/self/task/`` (Linux; the manager keeps
    ``ChildHandle.pid`` closed, so the scan is the sanctioned seam)."""
    children: set[int] = set()
    task_root = proc_root / "self" / "task"
    try:
        task_dirs = list(task_root.iterdir())
    except OSError:
        return []
    for task_dir in task_dirs:
        try:
            raw = (task_dir / "children").read_text()
        except OSError:
            continue
        for field in raw.split():
            if field.isdigit():
                children.add(int(field))
    return sorted(children)


def _read_vm_hwm(pid: int, proc_root: Path = Path("/proc")) -> int | None:
    """The child's peak resident set (VmHWM, kB) from
    ``/proc/<pid>/status``; None when unreadable (child gone, non-Linux)."""
    try:
        status = (proc_root / str(pid) / "status").read_text()
    except OSError:
        return None
    match = re.search(r"^VmHWM:\s+(\d+)\s+kB$", status, re.MULTILINE)
    return int(match.group(1)) if match else None


def _generation_child_pid(context_tokens: int, proc_root: Path = Path("/proc")) -> int | None:
    """The child whose cmdline launches ``--ctx-size <context_tokens>``
    (cmdline is world-readable; the embedding child's 2048 can never
    match a generation profile)."""
    for pid in _child_pids(proc_root):
        try:
            raw = (proc_root / str(pid) / "cmdline").read_bytes()
        except OSError:
            continue
        argv = raw.split(b"\0")
        for index, arg in enumerate(argv):
            if arg == b"--ctx-size" and index + 1 < len(argv):
                if argv[index + 1] == str(context_tokens).encode():
                    return pid
    return None


class _GpuSampler:
    """Best-effort GPU memory sampler: a daemon thread polling
    ``nvidia-smi --query-gpu=memory.used`` and keeping the per-GPU peak.
    Absence (no binary, command failure) is tolerated as ``None`` — the
    benchmark never fails for a missing sampler."""

    def __init__(self, binary: str | None, interval_s: float = 2.0) -> None:
        self._binary = binary
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._peak: dict[int, int] = {}
        self._thread: threading.Thread | None = None

    def __enter__(self) -> _GpuSampler:
        if self._binary:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._interval_s * 2 + 5.0)

    def _loop(self) -> None:
        binary = self._binary
        assert binary is not None  # the thread only starts when a binary was found
        while not self._stop.is_set():
            try:
                result = subprocess.run(  # noqa: S603 - fixed argv, no shell, tolerated-absent binary
                    [binary, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    timeout=10.0,
                    check=False,
                )
                if result.returncode == 0:
                    for index, line in enumerate(result.stdout.decode().splitlines()):
                        value = line.strip().removesuffix("Mi").strip()
                        if value.isdigit():
                            gpu = self._peak.get(index, 0)
                            self._peak[index] = max(gpu, int(value))
            except (OSError, subprocess.SubprocessError, ValueError):
                pass  # tolerated absence: the report carries null
            self._stop.wait(self._interval_s)

    def peak_used_mb(self) -> dict[int, int] | None:
        """The per-GPU peak used MB, or None when the sampler never
        observed anything (absent binary / no GPUs visible)."""
        return dict(self._peak) if self._peak else None


def _ttft_estimate_ms(prompt_ms: float, predicted_per_second: float) -> float | None:
    """The labeled TTFT estimate: prefill wall + the first token's mean
    decode slice. None when the decode rate is unusable (no tokens)."""
    if predicted_per_second <= 0:
        return None
    return prompt_ms + 1000.0 / predicted_per_second


def _write_benchmark_report(report: dict[str, Any], destination_dir: Path) -> Path:
    """Versioned JSON evidence (schema_version=1) under the gitignored
    benchmarks directory; the UTC-timestamped name keeps every run."""
    destination_dir.mkdir(parents=True, exist_ok=True)
    profile = report["profile"]["context_tokens"]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = destination_dir / f"bench-ctx{profile}-{stamp}.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _build_report(
    *,
    context_tokens: int,
    runtime_version: str | None,
    account: PromptTokenAccount,
    probe_prompt_chars: int,
    worst_case_targets: list[str],
    probe: dict[str, Any],
    peak_child_rss_kb: int | None,
    gpu_peak_mb: dict[int, int] | None,
    mapping_run: dict[str, Any],
    generated_at: str | None = None,
) -> dict[str, Any]:
    """The schema_version=1 benchmark report. Pins ride next to every
    number (the S7-09 reproducibility rule); the Q6 verdict is recorded,
    never asserted. ``worst_case_targets`` records exactly which top-8
    the run rendered — catalog identifiers only, never prompt content —
    so a report is reproducible against the pinned capacity selection."""
    return {
        "schema_version": 1,
        "generated_at": generated_at or datetime.now(UTC).isoformat(),
        "honesty_sentence": HONESTY_SENTENCE,
        "profile": {
            "context_tokens": context_tokens,
            "is_default": context_tokens == GENERATION_DEFAULT_CONTEXT_TOKENS,
            "generation_profile_constant": GENERATION_PROFILE_CONTEXT_TOKENS,
        },
        "pins": {
            "runtime_version": runtime_version,
            "model_id": "dev-generation",
            "embedding_model_id": "dev-embedding",
            "context_tokens": context_tokens,
            "max_output_tokens": GENERATION_DEFAULT_MAX_OUTPUT_TOKENS,
            "prompt_template_version": PROMPT_TEMPLATE_VERSION,
            "mapping_schema_version": "1",
            "retrieval_top_n": 8,
            "chunker_version": CHUNKER_VERSION,
        },
        "accounting": {
            "mode": account.mode,
            "system_tokens": account.system_tokens,
            "user_tokens": account.user_tokens,
            "templated_tokens": account.templated_tokens,
            "template_overhead_tokens": account.template_overhead_tokens,
            "output_reservation_tokens": account.output_reservation_tokens,
            "context_tokens": account.context_tokens,
            "budget_tokens": account.budget_tokens,
            "budget_unit": account.budget_unit,
            "fits": account.fits,
        },
        "worst_case_probe": {
            "prompt_chars": probe_prompt_chars,
            "targets": worst_case_targets,
            **probe,
            "call_timeout_s": EVALUATION_CALL_TIMEOUT_S,
        },
        "memory": {
            "peak_child_rss_kb": peak_child_rss_kb,
            "source": "/proc VmHWM of the --ctx-size matching child",
        },
        "gpu": {
            "peak_used_mb": gpu_peak_mb,
            "source": "nvidia-smi sampler thread" if gpu_peak_mb else None,
        },
        "mapping_run": mapping_run,
    }


# --- offline harness pins (6) --------------------------------------------------------


def test_benchmark_report_schema_is_versioned() -> None:
    """The report is schema_version=1 with the pinned blocks: profile,
    pins, accounting (the live R1 evidence slot), worst_case_probe with
    the Q6 timeout, memory, gpu (nullable), mapping_run."""
    report = _build_report(
        context_tokens=GENERATION_DEFAULT_CONTEXT_TOKENS,
        runtime_version="b12480-test",
        account=PromptTokenAccount(
            mode="tokenizer",
            system_tokens=64,
            user_tokens=1000,
            templated_tokens=1094,
            template_overhead_tokens=30,
            output_reservation_tokens=512,
            context_tokens=16_384,
            budget_tokens=15_872,
            budget_unit="tokens",
            fits=True,
        ),
        probe_prompt_chars=55_000,
        worst_case_targets=["AC-2(1)", "AC-2(3)"],
        probe={
            "prefill_tokens_per_second": 100.0,
            "predicted_per_second": 45.0,
            "ttft_estimate_ms": 12_345.0,
            "q6_prefill_within_call_timeout": True,
        },
        peak_child_rss_kb=8_500_000,
        gpu_peak_mb=None,
        mapping_run={"status": "succeeded", "wall_s": 120.0, "sections": []},
        generated_at="2026-12-03T00:00:00+00:00",
    )
    assert report["schema_version"] == 1
    assert set(report) == {
        "schema_version",
        "generated_at",
        "honesty_sentence",
        "profile",
        "pins",
        "accounting",
        "worst_case_probe",
        "memory",
        "gpu",
        "mapping_run",
    }
    assert report["profile"]["is_default"] is True
    assert report["pins"]["prompt_template_version"] == PROMPT_TEMPLATE_VERSION
    assert report["accounting"]["template_overhead_tokens"] == 30
    assert report["worst_case_probe"]["targets"] == ["AC-2(1)", "AC-2(3)"]
    assert report["gpu"] == {"peak_used_mb": None, "source": None}
    assert HONESTY_SENTENCE in report["honesty_sentence"]


def test_proc_children_scan_finds_a_spawned_dummy_child(
    tmp_path: Path,
) -> None:
    """The /proc seam finds a REAL spawned child of this process (the
    manager keeps child pids closed — this scan is how the benchmark
    attributes RSS)."""
    if sys.platform != "linux":  # /proc is Linux-only; Windows CI skips
        pytest.skip("/proc task children scan is Linux-only")
    proc_root = Path("/proc")
    before = set(_child_pids(proc_root))
    child = subprocess.Popen(  # noqa: S603 - fixed argv, no shell, this interpreter
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10.0
        found: set[int] = set()
        while time.monotonic() < deadline:
            found = set(_child_pids(proc_root)) - before
            if child.pid in found:
                break
            time.sleep(0.05)
        assert child.pid in found
    finally:
        child.terminate()
        child.wait(timeout=10.0)


def test_vm_hwm_parser_reads_proc_status(tmp_path: Path) -> None:
    """The VmHWM parser reads the sanctioned line of a synthesized
    status file and answers None for an unreadable child."""
    proc_root = tmp_path / "proc"
    status_dir = proc_root / "4242"
    status_dir.mkdir(parents=True)
    (status_dir / "status").write_text(
        "Name:\tllama-server\n"
        "VmPeak:\t 9999999 kB\n"
        "VmHWM:\t 8388608 kB\n"
        "VmRSS:\t 8000000 kB\n",
        encoding="utf-8",
    )
    assert _read_vm_hwm(4242, proc_root) == 8_388_608
    assert _read_vm_hwm(999999, proc_root) is None


def test_gpu_sampler_tolerates_absence() -> None:
    """No binary (or a failing one) is a tolerated absence: the sampler
    stays silent and the report slot answers None — never an error."""
    with _GpuSampler(None) as sampler:
        assert sampler.peak_used_mb() is None
    with _GpuSampler(str(Path("/nonexistent/nvidia-smi")), interval_s=0.05) as sampler:
        time.sleep(0.2)  # a few failed polls
        assert sampler.peak_used_mb() is None


def test_ttft_formula_is_labeled_estimate() -> None:
    """TTFT = prompt_ms + 1000 / predicted_per_second (D5's formula);
    an unusable decode rate answers None rather than dividing by zero."""
    assert _ttft_estimate_ms(prompt_ms=500.0, predicted_per_second=50.0) == 520.0
    assert _ttft_estimate_ms(prompt_ms=0.0, predicted_per_second=1.0) == 1000.0
    assert _ttft_estimate_ms(prompt_ms=500.0, predicted_per_second=0.0) is None
    assert _ttft_estimate_ms(prompt_ms=500.0, predicted_per_second=-1.0) is None


def test_report_writer_writes_versioned_json(tmp_path: Path) -> None:
    """The writer lands schema_version=1 JSON with the honesty sentence
    under the destination dir, named bench-ctx<profile>-<UTC>.json."""
    report = _build_report(
        context_tokens=GENERATION_PROFILE_CONTEXT_TOKENS,
        runtime_version=None,
        account=PromptTokenAccount(
            mode="estimate",
            system_tokens=0,
            user_tokens=0,
            templated_tokens=0,
            template_overhead_tokens=0,
            output_reservation_tokens=0,
            context_tokens=32_768,
            budget_tokens=127_488,
            budget_unit="chars",
            fits=True,
        ),
        probe_prompt_chars=55_000,
        worst_case_targets=["SR-6(1)"],
        probe={"prefill_tokens_per_second": None, "q6_prefill_within_call_timeout": None},
        peak_child_rss_kb=None,
        gpu_peak_mb={0: 4096},
        mapping_run={"status": "failed", "wall_s": 1.0, "sections": []},
        generated_at="2026-12-03T00:00:00+00:00",
    )
    path = _write_benchmark_report(report, tmp_path)
    assert path.name.startswith("bench-ctx32768-") and path.name.endswith(".json")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["schema_version"] == 1
    assert loaded["profile"]["is_default"] is False
    assert loaded["honesty_sentence"] == HONESTY_SENTENCE
    # JSON object keys are always strings — int GPU indices stringify on round-trip.
    assert loaded["gpu"]["peak_used_mb"] == {"0": 4096}


# --- the gated benchmarks (2) -------------------------------------------------------


class _ProfileCache:
    """Module-scoped lazy cache: one real runtime per profile, stopped at
    module teardown (the S7-08 discipline — no child outlives the
    module)."""

    def __init__(self) -> None:
        self.runtimes: dict[int, SimpleNamespace] = {}
        self._tmp_factory: Any = None

    def attach_tmp_factory(self, factory: Any) -> None:
        self._tmp_factory = factory

    def runtime_for(self, context_tokens: int, catalog_template: Path) -> SimpleNamespace:
        existing = self.runtimes.get(context_tokens)
        if existing is not None:
            return existing
        assert self._tmp_factory is not None
        assert MODEL_ENV.generation is not None and MODEL_ENV.embedding is not None
        data_dir = self._tmp_factory.mktemp(f"mapping-bench-{context_tokens}")
        shutil.copyfile(catalog_template, storage.database_path(data_dir))
        database = initialize_database(data_dir)
        manager = ModelRuntimeManager(MODEL_ENV.server)
        generation_config = GenerationServerConfig(
            model_path=MODEL_ENV.generation,
            model_id="dev-generation",
            # THE profile under test: the PD-030 default or the extended
            # generation profile — the whole point of the benchmark.
            context_tokens=context_tokens,
        )
        embedding_config = EmbeddingServerConfig(
            model_path=MODEL_ENV.embedding,
            model_id="dev-embedding",
            expected_dimensions=EXPECTED_EMBEDDING_DIMENSIONS,
        )
        descriptor = manager.start("generation", generation_config, display_name=_DISPLAY_NAME)
        manager.start("embedding", embedding_config, display_name=_DISPLAY_NAME)
        # Synthetic registry rows (the §4.8 identity, one write tx per
        # level — the flush-order rule).
        with database.session(write=True) as session:
            session.add(
                ModelFile(
                    id="dev-generation",
                    role="generation",
                    display_name=_DISPLAY_NAME,
                    path=str(MODEL_ENV.generation),
                    sha256_hash=_GENERATION_DIGEST,
                    size_bytes=MODEL_ENV.generation.stat().st_size,
                )
            )
        with database.session(write=True) as session:
            session.add(
                ModelFile(
                    id="dev-embedding",
                    role="embedding",
                    display_name=_DISPLAY_NAME,
                    path=str(MODEL_ENV.embedding),
                    sha256_hash=_EMBEDDING_DIGEST,
                    size_bytes=MODEL_ENV.embedding.stat().st_size,
                    embedding_dimensions=EXPECTED_EMBEDDING_DIMENSIONS,
                )
            )
        coordinator = AnalysisCoordinator(database, manager, execute_inline=True)
        service = AnalysisRunService(database, manager, coordinator)
        loaded = load_artifacts()
        by_file = {artifact.entry.file: artifact for artifact in loaded}
        seeded = seed_dataset(database, (by_file[_REALISTIC_FILE],))
        self.runtimes[context_tokens] = SimpleNamespace(
            database=database,
            manager=manager,
            coordinator=coordinator,
            service=service,
            descriptor=descriptor,
            seeded=seeded,
        )
        return self.runtimes[context_tokens]

    def dispose(self) -> None:
        for runtime in self.runtimes.values():
            runtime.manager.stop_all()
            runtime.database.dispose()
        self.runtimes.clear()


@pytest.fixture(scope="module")
def bench_cache(tmp_path_factory: Any, catalog_template: Path) -> Iterator[_ProfileCache]:
    cache = _ProfileCache()
    cache.attach_tmp_factory(tmp_path_factory)
    yield cache
    cache.dispose()


def _worst_case_prompt(database: Database) -> tuple[str, list[str]]:
    """The D6 worst case rendered against the REAL shipped release the
    catalog template carries (the capacity module's selection helpers —
    one definition of the worst case, two consumers). Returns the prompt
    plus the chosen targets' business identifiers (for the report)."""
    snapshot = _snapshot_targets(database)
    targets: list[SuppliedTarget] = []
    chosen: list[str] = []
    for order, (target, parent) in enumerate(_top8_targets(snapshot)):
        chosen.append(target.identifier)
        if target.enhancement_id is not None and parent is not None:
            targets.append(
                SuppliedTarget(
                    n=order + 1,
                    control_identifier=parent.identifier,
                    control_title=parent.title,
                    control_text=parent.text,
                    enhancement_identifier=target.identifier,
                    enhancement_title=target.title,
                    enhancement_text=target.text,
                    parent_control_text=parent.text,
                )
            )
        else:
            targets.append(
                SuppliedTarget(
                    n=order + 1,
                    control_identifier=target.identifier,
                    control_title=target.title,
                    control_text=target.text,
                )
            )
    return (
        render_user_prompt(
            framework_name=snapshot.framework_id,
            framework_version=snapshot.framework_version,
            section_id="bench-worst-case-section",
            locator="lines 1-15",
            section_text=SECTION_TEXT,
            targets=targets,
        ),
        chosen,
    )


def _run_benchmark(cache: _ProfileCache, context_tokens: int, catalog_template: Path) -> Path:
    """One profile, end to end: real children, the worst-case probe
    (accounting + one timed generation), one realistic mapping run, the
    report. Structural honesty only — never a quality assertion."""
    runtime = cache.runtime_for(context_tokens, catalog_template)
    provider = runtime.manager.get("generation")
    assert provider is not None
    user_prompt, worst_case_targets = _worst_case_prompt(runtime.database)

    # R1 LIVE EVIDENCE: the real /apply-template + /tokenize round trip,
    # through the production account_prompt seam.
    accounting = (
        provider.account_prompt(SYSTEM_PROMPT, user_prompt)
        if isinstance(provider, PromptAccountingCapable)
        else None
    )
    assert accounting is not None, "LlamaCppProvider must implement PromptAccountingCapable"
    assert accounting.mode in ("tokenizer", "estimate")
    print(
        f"=== S8-11-02 live accounting probe (ctx {context_tokens}) ===\n"
        f"mode={accounting.mode} system={accounting.system_tokens} "
        f"user={accounting.user_tokens} templated={accounting.templated_tokens} "
        f"overhead={accounting.template_overhead_tokens} "
        f"budget={accounting.budget_tokens}{accounting.budget_unit} fits={accounting.fits}"
    )

    probe: dict[str, Any] = {
        "prompt_tokens": None,
        "prompt_ms": None,
        "prefill_tokens_per_second": None,
        "output_tokens": None,
        "predicted_ms": None,
        "predicted_per_second": None,
        "ttft_estimate_ms": None,
        "q6_prefill_within_call_timeout": None,
        "note": None,
    }
    gpu_peak_mb: dict[int, int] | None = None
    with _GpuSampler(shutil.which("nvidia-smi")) as sampler:
        started = time.monotonic()
        try:
            structured = provider.generate(
                user_prompt,
                MAPPING_JSON_SCHEMA,
                timeout_s=EVALUATION_CALL_TIMEOUT_S,
                system_prompt=SYSTEM_PROMPT,
            )
        except ModelRuntimeError as exc:
            # A call-timeout here IS the Q6 finding (recorded, never
            # asserted — the constant is owner-gated).
            probe["note"] = f"probe generate failed: {exc.code}"
            if exc.code == "request_timeout":
                probe["q6_prefill_within_call_timeout"] = False
        else:
            usage = structured.usage
            if usage is not None and usage.prompt_ms is not None:
                prompt_tokens = usage.prompt_tokens or 0
                output_tokens = usage.output_tokens or 0
                predicted_per_second = (
                    output_tokens / (usage.predicted_ms / 1000.0)
                    if usage.predicted_ms and output_tokens
                    else None
                )
                prefill = prompt_tokens / (usage.prompt_ms / 1000.0) if prompt_tokens else None
                probe.update(
                    prompt_tokens=prompt_tokens,
                    prompt_ms=usage.prompt_ms,
                    prefill_tokens_per_second=prefill,
                    output_tokens=output_tokens,
                    predicted_ms=usage.predicted_ms,
                    predicted_per_second=predicted_per_second,
                    ttft_estimate_ms=(
                        _ttft_estimate_ms(usage.prompt_ms, predicted_per_second)
                        if predicted_per_second
                        else None
                    ),
                    q6_prefill_within_call_timeout=usage.prompt_ms
                    < EVALUATION_CALL_TIMEOUT_S * 1000.0,
                )
        gpu_peak_mb = sampler.peak_used_mb()
    probe_wall_s = time.monotonic() - started

    # The end-to-end mapping latency: ONE realistic artifact run inline.
    run_started = time.monotonic()
    run_id = runtime.service.create_run(runtime.seeded.by_file(_REALISTIC_FILE).artifact_id)
    assert runtime.coordinator.run_pending_sync() == 1
    mapping_wall_s = time.monotonic() - run_started
    with runtime.database.session() as session:
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        status = str(run.status)
        sections = [
            {
                "sequence_index": int(row.sequence_index),
                "outcome": str(row.outcome),
                "attempt_count": int(row.attempt_count),
                "wall_s": (
                    (row.completed_at - row.started_at).total_seconds()
                    if row.completed_at is not None and row.started_at is not None
                    else None
                ),
            }
            for row in session.execute(
                select(
                    ArtifactSection.sequence_index,
                    AnalysisRunSectionResult.outcome,
                    AnalysisRunSectionResult.attempt_count,
                    AnalysisRunSectionResult.started_at,
                    AnalysisRunSectionResult.completed_at,
                )
                .join(
                    ArtifactSection,
                    ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id,
                )
                .where(AnalysisRunSectionResult.analysis_run_id == run_id)
                .order_by(ArtifactSection.sequence_index)
            ).all()
        ]
    assert status in _TERMINAL_RUN_STATUSES
    mapping_run = {
        "status": status,
        "wall_s": mapping_wall_s,
        "sections": sections,
        "wall_source": (
            "client wall for the run; per-section from persisted started_at/completed_at"
        ),
    }

    peak_rss_kb: int | None = None
    child_pid = _generation_child_pid(context_tokens)
    if child_pid is not None:
        peak_rss_kb = _read_vm_hwm(child_pid)

    report = _build_report(
        context_tokens=context_tokens,
        runtime_version=runtime.descriptor.runtime_version,
        account=accounting,
        probe_prompt_chars=len(user_prompt),
        worst_case_targets=worst_case_targets,
        probe={**probe, "probe_wall_s": probe_wall_s},
        peak_child_rss_kb=peak_rss_kb,
        gpu_peak_mb=gpu_peak_mb,
        mapping_run=mapping_run,
    )
    print(
        f"=== S8-11-02 benchmark ctx={context_tokens} ===\n"
        f"probe: {json.dumps({k: v for k, v in probe.items() if k != 'note'})}\n"
        f"peak_child_rss_kb={peak_rss_kb} gpu_peak_mb={gpu_peak_mb}\n"
        f"mapping_run: status={status} wall_s={mapping_wall_s:.1f} "
        f"sections={[s['outcome'] for s in sections]}"
    )
    return _write_benchmark_report(report, BENCHMARK_DIR)


@pytest.mark.skipif(bool(_GATE), reason=_GATE)
def test_mapping_benchmark_default_profile(
    bench_cache: _ProfileCache, catalog_template: Path
) -> None:
    """The PD-030 default profile (16,384): the full benchmark, one
    report. The Q6 verdict rides the report, never an assert."""
    path = _run_benchmark(bench_cache, GENERATION_DEFAULT_CONTEXT_TOKENS, catalog_template)
    assert path.is_file()


@pytest.mark.skipif(bool(_GATE), reason=_GATE)
def test_mapping_benchmark_extended_profile(
    bench_cache: _ProfileCache, catalog_template: Path
) -> None:
    """The extended profile (32,768): the full benchmark, one report.
    The Q6 verdict rides the report, never an assert."""
    path = _run_benchmark(bench_cache, GENERATION_PROFILE_CONTEXT_TOKENS, catalog_template)
    assert path.is_file()
