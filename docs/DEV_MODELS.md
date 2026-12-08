# ControlGauge — Sprint 5 Development Models

Status: Sprint 5 (S5-01..S5-07). Reproducibility doc for the two **development/validation
models** approved for Sprint 5 by the owner (`docs/planning/DECISION_LOG.md`
PD-023). Both are **development/validation only — not a production decision**
(Sprint 6 curates the production catalog independently).

Everything a fresh developer needs to provision the models and the runtime from
this document alone is below. No machine-specific path is referenced by code:
dev-model filenames and paths may appear only in `docs/` and `tests/`
(enforced by `service/tests/test_model_config.py::test_model_agnostic_source_guard`).

## 1. Models

### Generation — Qwen2.5-7B-Instruct Q4_K_M

- Source: official `Qwen/Qwen2.5-7B-Instruct-GGUF` (Hugging Face), split GGUF,
  2 shards.
- Shards (byte sizes verified 2026-11-17, sizes match the official manifest):

  | File | Bytes | SHA-256 |
  |---|---|---|
  | `qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf` | 3,993,201,344 | `dfce12e3862a5283ccfb88221b48480e58745165de856439950d0f22590580db` |
  | `qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf` | 689,872,288 | `539cf93f78e887edea1c04e2d7d8cdaca9d01dae9c9025bcb8accbe29df3d72a` |

- Both shards must sit in the same directory; llama-server is given **shard 1**.

### Embedding — nomic-embed-text-v1.5 Q4_K_M

- Source: official `nomic-ai/nomic-embed-text-v1.5-GGUF` (Hugging Face), single file.
- `nomic-embed-text-v1.5.Q4_K_M.gguf` — 84,106,624 bytes,
  SHA-256 `d4e388894e09cf3816e8b0896d81d265b55e7a9fff9ab03fe8bf4ef5e11295ac`.
- Expected embedding dimensionality: **768**. This number comes from the model
  card — **verify it from the server, don't trust it**: Sprint 5's integration
  tests assert the server-reported dimension against this value and this
  document is corrected if they disagree (S5-04). Server-observed on this dev
  box, 2026-11-17 (S5-02 evidence run): the embeddings response carried
  **768 floats** per vector.

## 2. Runtime — llama.cpp b12480

- Release: **b12480**, commit `7f106b545`, official `ubuntu-x64` CPU build.
- Tarball: `llama-b12480-bin-ubuntu-x64.tar.gz` — 23,689,039 bytes,
  SHA-256 `a68e43192d643097825477fdd6d067b8c3b48333962aac4c12a67c11babacfc0`.
- Extraction layout: the tarball contains a single `llama-b12480/` directory;
  extract it into your models root. The binary is `llama-b12480/llama-server`
  and the bundled `libggml*.so` libraries sit **beside it** — the binary has
  RUNPATH `$ORIGIN`, so they self-resolve and **`LD_LIBRARY_PATH` is not
  needed** (verified on the dev box, 2026-11-17).
- Expected `llama-server --version` output (first line):

  ```
  version: 1.0.0-dev (build 12480, commit 7f106b545)
  built with GNU 11.4.0 for Linux x86_64
  ```

- Flag table used by the provider (verified against this binary's `--help`):
  see `docs/planning/BATCH_JOBS.md` S5-01 / the Sprint 5 spec — `--host`,
  `--port`, `--model`, `--ctx-size`, `--threads`, `--gpu-layers`, `--parallel`,
  `--embedding`, `--no-webui`, `--no-slots`; credential via the `LLAMA_API_KEY`
  environment variable (never `--api-key`, per D-017). Any drift found on a
  future re-pin is recorded here.

## 3. Download / verify steps

`$CONTROLGAUGE_MODELS_ROOT` is a placeholder for wherever you keep models on
your machine (dev-box example: `~/ai-workbench/models/controlgauge/` — an
example only, never referenced by code). The service consumes only the env
vars in §7.

```bash
export CONTROLGAUGE_MODELS_ROOT="$HOME/ai-workbench/models/controlgauge"  # example
mkdir -p "$CONTROLGAUGE_MODELS_ROOT" && cd "$CONTROLGAUGE_MODELS_ROOT"

# Runtime (release b12480, ubuntu-x64 CPU build)
curl -L -o llama-b12480-bin-ubuntu-x64.tar.gz \
  https://github.com/ggml-org/llama.cpp/releases/download/b12480/llama-b12480-bin-ubuntu-x64.tar.gz
sha256sum llama-b12480-bin-ubuntu-x64.tar.gz
#   expect a68e43192d643097825477fdd6d067b8c3b48333962aac4c12a67c11babacfc0
tar -xzf llama-b12480-bin-ubuntu-x64.tar.gz   # -> ./llama-b12480/llama-server

# Generation model (2 shards)
curl -L -o qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf \
  "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"
curl -L -o qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf \
  "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf"
sha256sum qwen2.5-7b-instruct-q4_k_m-0000[12]-of-00002.gguf
#   expect dfce12e3862a5283ccfb88221b48480e58745165de856439950d0f22590580db (shard 1)
#   expect 539cf93f78e887edea1c04e2d7d8cdaca9d01dae9c9025bcb8accbe29df3d72a (shard 2)

# Embedding model
curl -L -o nomic-embed-text-v1.5.Q4_K_M.gguf \
  "https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q4_K_M.gguf"
sha256sum nomic-embed-text-v1.5.Q4_K_M.gguf
#   expect d4e388894e09cf3816e8b0896d81d265b55e7a9fff9ab03fe8bf4ef5e11295ac

./llama-b12480/llama-server --version
#   expect: version: 1.0.0-dev (build 12480, commit 7f106b545)
```

## 4. Split-GGUF note

llama-server loads split GGUFs when given the **first shard**
(`*-00001-of-00002.gguf`); it locates the remaining shards automatically.
Verified empirically at dev time by
`service/tests/test_model_integration.py::test_integration_start_health_stop_generation_model`
(S5-02) — **passing on this dev box, 2026-11-17**. On a fresh machine, until
that test passes locally, treat loading as an assumption, per the Sprint 5
risk register.

## 5. Server auth matrix

Verified 2026-11-17 on this dev box against llama.cpp **b12480** with the real
dev models (embedding server probed directly; the generation child is covered
by `service/tests/test_model_integration.py::test_integration_unauthorized_local_request_rejected`).
`✗ 401` = rejected with HTTP 401 and body
`{"error":{"message":"Invalid API Key","type":"authentication_error",...}}`.
The provider always sends `Authorization: Bearer <credential>` on every
request it makes — harmless on the exempt endpoint, required everywhere else.

| Endpoint | Without credential | With that child's own credential |
|---|---|---|
| `GET /health` | **200 — auth-exempt** (`{"status":"ok"}`; readiness polling relies on this) | 200 |
| `GET /props` | ✗ 401 | 200 |
| `POST /v1/chat/completions` (generation child) | ✗ 401 | 200 |
| `POST /v1/embeddings` (embedding child) | ✗ 401 | 200 |

Per-launch credential isolation (D-017), same run: the two concurrently
running children hold **different** credentials (asserted), and the
generation launch's credential is **rejected by the embedding child with
401** — one launch's credential never opens another child.

Further verified response shapes on this build (S5-02):

- `GET /props` (authenticated) carries `build_info` as a **flat string**,
  e.g. `"b12480-7f106b545"`; `describe()` surfaces exactly that string,
  bounded to 64 chars. The payload's `model_path` field is never read or
  copied (asserted by `test_integration_props_metadata_is_closed`).
- `POST /v1/embeddings` returns the OpenAI-style envelope
  `{model, object, usage: {prompt_tokens, total_tokens},
  data: [{embedding: [<768 floats>], index, object}]}` — no `timings` block
  on this endpoint.
- Flag drift check (args builder vs the §2 table): the S5-02 builder emits
  exactly `--host 127.0.0.1 --port <port> --model <path> --ctx-size 2048
  --parallel 1 --no-webui --no-slots --embedding` for the embedding config,
  omitting `--threads`/`-ngl` while unset — **no drift**.

### 5.1 Structured generation (S5-03 evidence, 2026-11-17)

- **`response_format` nesting verified**: b12480 accepts the OpenAI-style
  `{"type": "json_schema", "json_schema": {"name": ..., "schema": {...}}}`
  on `POST /v1/chat/completions` (chat template applied). The documented
  `/completion` fallback was **not needed**; the provider's single
  `generate()` method stands.
- **Grammar = shape, not range** (found live): b12480's `json_schema`
  grammar enforces the enum literals, object/array structure, and the
  *shape* of a number — but **not numeric `minimum`/`maximum`**. Observed
  on the real model: a free-invented `confidence` of
  `0.9555555555555556E1000000000000000` passes the grammar (valid JSON
  number shape) and parses to `inf`, which deterministic validation then
  rejects with `schema_validation_failed`. Across repeated free-form
  (unpinned-value) runs, overflowing-exponent answers showed up roughly
  **1 in 5** — so ranged schemas on this binary should expect a
  deterministic-validation rejection rate of that order and budget a
  retry accordingly. Division of labor is therefore: **sampler enforces
  shape; deterministic validation (B2) enforces ranges and every other
  semantic constraint.** Sprint 6's pipeline schemas should not rely on
  grammar-level numeric ranges.
- **Sampler enforcement vs semantic quality (PD-023)**: N=5 runs of a
  deliberately nonsensical prompt ("how the number seven migrates for the
  winter, in iambic pentameter") under the enum grammar produced 5/5
  schema-conformant answers — `relationship_type: "REFERENCES"` every
  time, confidences `0.9555…/1.0` — i.e. conformant shape, meaningless
  content. Conformance is the sampler's guarantee; meaningfulness is the
  prompt's.
- **Offline evidence**: the integration module runs every test under the
  `offline_guard` fixture (any non-loopback `connect`/`create_connection`
  attempt raises), and a real structured generation passes under it. The
  optional hard form on Linux:

  ```bash
  unshare -rn sh -c 'ip link set lo up && pytest service/tests/test_model_integration.py'
  ```

  Dev-box outcome (2026-11-17, S5-07): the hard form is **not obtainable
  here** — this machine blocks unprivileged user namespaces via AppArmor
  (`kernel.apparmor_restrict_unprivileged_userns = 1`; `unshare -rn` fails
  with `write failed /proc/self/uid_map: Operation not permitted`). Enabling
  it would be a per-machine system change, so the `offline_guard` run remains
  the offline evidence of record (all 20 integration tests pass under it,
  including a real structured generation and the full exit flow).

### 5.2 Embeddings (S5-04 evidence, 2026-11-17)

- **Dimension verified from the server**: real nomic-embed-text-v1.5 Q4_K_M
  embeddings carry **768 floats** (matches the model card; asserted by
  `test_integration_embedding_finite_and_dimensioned` against the
  conftest-pinned `EXPECTED_EMBEDDING_DIMENSIONS = 768`). Same-process
  determinism verified (identical input → identical vectors); restart
  determinism is a baseline observation, not a guarantee.
- **Normalization / metric (D-025)**: the server runs with the default
  `--embd-normalize 2` = **euclidean/L2**, i.e. vectors are L2-normalized.
  Consequence for consumers: on L2-normalized vectors, **cosine similarity
  ≡ dot product** — Sprint 8 picks the similarity metric
  (`EmbeddingServerConfig.embedding_similarity_metric`, reserved `"cosine"`);
  `embedding_normalization` (reserved `"l2"`) documents what the server does.
- **Model-specific preprocessing is NOT implemented in Sprint 5**: nomic's
  task prefixes (`search_document:` / `search_query:`) are a retrieval-
  quality concern for **Sprint 8** — recorded here so it isn't rediscovered.
  The provider interface stays model-agnostic (no prefixes anywhere in
  code).

## 6. Hardware notes

- Dev box: Linux x86_64. The machine's **three RTX PRO 6000 GPUs are
  detectable** (Sprint 6 hardware detection enumerates them via the real
  `nvidia-smi` path, ≈95.6 GiB each — see §9) but are **occupied by another
  workload**, so the llama-server children here still run CPU-only with
  `-ngl` (GPU layers) left unset; **GPU *inference* deployments remain
  configurable, not tested** (PD-023 owner requirement 2 is satisfied as
  configurability; the Sprint 6 GPU *recommendation* path, by contrast, IS
  exercised on real hardware — §9).
- CPU baseline for context (development box, not a requirement): model load
  of the 7B Q4_K_M takes tens of seconds; see §8 for measured baselines.

## 7. Execution instructions

The service consumes these env vars (prefix `CONTROLGAUGE_`, see
`service/src/controlgauge_service/config.py`):

| Variable | Meaning |
|---|---|
| `CONTROLGAUGE_LLAMA_SERVER` | absolute path of the `llama-server` binary; **required to start any model** — absent → start rejected `runtime_binary_missing` (fail closed; packaged-app provisioning is Sprint 16's concern) |
| `CONTROLGAUGE_MODEL_DIR` | absolute default browse root for the model-import dialog (import accepts any absolute path) |

Integration tests additionally read (see `service/tests/conftest.py` — they
skip cleanly when these are unset, so Windows CI never needs them):

| Variable | Meaning |
|---|---|
| `CONTROLGAUGE_TEST_LLAMA_SERVER` | path of the `llama-server` binary for real-model integration tests |
| `CONTROLGAUGE_TEST_MODEL_GENERATION` | path of the generation model's **first shard** |
| `CONTROLGAUGE_TEST_MODEL_EMBEDDING` | path of the embedding model |

Dev-box example (exported in the dev shell, never committed):

```bash
export CONTROLGAUGE_LLAMA_SERVER="$CONTROLGAUGE_MODELS_ROOT/llama-b12480/llama-server"
export CONTROLGAUGE_TEST_LLAMA_SERVER="$CONTROLGAUGE_LLAMA_SERVER"
export CONTROLGAUGE_TEST_MODEL_GENERATION="$CONTROLGAUGE_MODELS_ROOT/qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"
export CONTROLGAUGE_TEST_MODEL_EMBEDDING="$CONTROLGAUGE_MODELS_ROOT/nomic-embed-text-v1.5.Q4_K_M.gguf"
```

## 8. Performance baselines

Recorded 2026-11-17 by
`service/tests/test_model_integration.py::test_integration_sprint5_exit_flow_offline`,
which prints this table to the test log on every run (`pytest -s`).
**Development baselines on this dev box only — NOT acceptance thresholds**
(they exist to inform Sprint 6's hardware-recommendation thresholds, never to
gate anything). **GPU deployments are untested here** — CPU-only box, `-ngl`
unset (§6).

Environment:

- Binary: llama.cpp **b12480**, commit `7f106b545` (ubuntu-x64 CPU build, §2).
- Models (SHA-256 from §1): generation
  `qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf`
  `dfce12e3862a5283ccfb88221b48480e58745165de856439950d0f22590580db` with
  shard 2 `539cf93f78e887edea1c04e2d7d8cdaca9d01dae9c9025bcb8accbe29df3d72a`;
  embedding `nomic-embed-text-v1.5.Q4_K_M.gguf`
  `d4e388894e09cf3816e8b0896d81d265b55e7a9fff9ab03fe8bf4ef5e11295ac`.
- CPU: `AMD Ryzen Threadripper PRO 7985WX 64-Cores` — x86_64, 128 logical
  CPUs, max clock 5367 MHz (`lscpu`), CPU-only inference.

Method (Sprint 5 spec, adapted to what b12480 actually exposes): one warm-up
generation excluded, then 5 measured runs of one fixed prompt under
`NESTED_SCHEMA`, then 10 measured embeds of one fixed short input. The
measured runs ride a **warm prompt cache** (b12480 reports `cache_n > 0` on
repeats), so these are warm-cache numbers. Generation rows read b12480's
`timings` block (`prompt_ms`/`predicted_ms`) — verified present on
`/v1/chat/completions` — plus client-side wall ms; the **embeddings endpoint
exposes no `timings`** (its usage carries only `prompt_tokens`/`total_tokens`),
so embedding latency is client-side wall ms. Memory is the child's `VmRSS`
from `/proc/<pid>/status` right after load (Linux; **not captured on Windows**
— no Windows dev box in Sprint 5).

Structured generation (7B Q4_K_M, ctx 8192, defaults of §S5-01):

| run | wall_ms | prompt_tokens | output_tokens | prompt_ms | predicted_ms | tok/s (server) | tok/s (client) |
|---|---|---|---|---|---|---|---|
| 1 | 1273.8 | 63 | 58 | 33.8 | 1238.1 | 46.8 | 45.5 |
| 2 | 1273.2 | 63 | 58 | 33.9 | 1237.4 | 46.9 | 45.6 |
| 3 | 1293.2 | 63 | 58 | 36.8 | 1254.4 | 46.2 | 44.9 |
| 4 | 1273.9 | 63 | 58 | 34.2 | 1237.8 | 46.9 | 45.5 |
| 5 | 1283.2 | 63 | 58 | 34.1 | 1247.2 | 46.5 | 45.2 |

`tok/s (server)` = `output_tokens / (predicted_ms / 1000)` (server-side
decode timing); `tok/s (client)` = `output_tokens / wall` — what the service
actually waits for, HTTP overhead included; use that one when budgeting UI
timeouts.

Embedding latency (nomic-embed-text-v1.5 Q4_K_M, client-side wall ms, n=10):
3.9, 4.0, 3.9, 3.9, 3.9, 3.9, 3.9, 3.8, 3.9, 3.8 — **mean 3.9 ms**.

Child memory (`VmRSS` after load, from `/proc/<pid>/status`, Linux):

| child | VmRSS after load |
|---|---|
| generation (Qwen2.5-7B Q4_K_M, ctx 8192) | 7928.7 MiB |
| embedding (nomic-embed-text-v1.5 Q4_K_M, ctx 2048) | 158.2 MiB |

Reading notes for Sprint 6 (context, not thresholds): warm structured answers
of ~60 output tokens cost ~1.3 s end-to-end on this CPU (~46 tok/s decode);
the generation child's ~7.9 GiB resident set (mapped weights + preallocated
8192-token KV cache) is the per-instance RAM number to budget; restart
determinism of these numbers is not guaranteed (fresh box, cold page cache,
or a binary re-pin all shift them).

## 9. Sprint 6 exit-validation evidence

Recorded 2026-11-23 by `service/tests/test_integration_sprint6_exit_flow.py`
(S6-08; runs with the dev gates set, offline-guarded — loopback + local
probes only) and `service/tests/test_download_integration.py` (the
real-network download E2E). This is the evidence behind the SPRINTS.md
Sprint 6 exit criteria; limitations are stated, not smoothed over.

### 9.1 Detected hardware (`GET /hardware`, this box)

```json
{
  "os_name": "linux", "os_version": "7.0.0-42-generic",
  "cpu_model": "x86_64", "cpu_cores_logical": 128,
  "ram_total_bytes": 1081232535552, "ram_available_bytes": 1042004402176,
  "gpus": [
    {"vendor": "nvidia", "name": "NVIDIA RTX PRO 6000 Blackwell Max-Q Workstation Edition",
     "vram_bytes": 102641958912},
    {"vendor": "nvidia", "name": "NVIDIA RTX PRO 6000 Blackwell Max-Q Workstation Edition",
     "vram_bytes": 102641958912},
    {"vendor": "nvidia", "name": "NVIDIA RTX PRO 6000 Blackwell Max-Q Workstation Edition",
     "vram_bytes": 102641958912}
  ],
  "model_dir_free_bytes": 340225961984,
  "detection_complete": true
}
```

(The spec anticipated a no-GPU dev box; the box grew GPUs between Sprint 5
and Sprint 6, so the REAL multi-GPU `nvidia-smi` enumeration is validated
here and the no-GPU case stays covered by the parsing/route fixtures. The
GPUs are occupied by another workload — occupancy ≠ absence. VRAM values
are driver-reported totals, not free-at-runtime.)

### 9.2 Recommendation verdicts (`GET /recommendations` + the three profiles)

Detected hardware decides on the REAL GPU path (aggregate 3×0.9×95.6 GiB and
per-GPU share both clear every entry): all four catalog entries
**`recommended`**, all three pairs **`simultaneous`** (14B total
12,209,335,968 B vs ≈92.4 GiB per-GPU budget). Footprint estimates are
identical across every hardware source:

| entry | total_bytes | detected / workstation-32gb / enterprise-288gb | consumer-cpu |
|---|---|---|---|
| qwen2.5-1.5b-instruct-q4-k-m | 1,996,446,854 | recommended / simultaneous | recommended / simultaneous |
| qwen2.5-7b-instruct-q4-k-m | 6,226,577,504 | recommended / simultaneous | recommended / simultaneous |
| qwen2.5-14b-instruct-q4-k-m | 12,209,335,968 | recommended / simultaneous | **infeasible** `insufficient_ram` |
| nomic-embed-text-v1.5-q4-k-m | 513,603,354 | recommended / simultaneous | recommended / simultaneous |

The honest no-ceiling property holds: the **enterprise-288gb profile
recommends the FULL catalog** (nothing is withheld by hardware — only ever
by the curator gate), workstation-32gb is all recommended, and consumer-cpu
never auto-promotes the 14B while the FAST tier serves it.

Limitations: this box's three GPUs are EQUAL, so the uneven-bank straggler
case (aggregate passes, one GPU's share fails) remains synthetic-fixture
only; the Windows DXGI detection path is fixture-verified until the owner's
Windows machine run (SPRINTS.md exit criterion 1's Windows half).

### 9.3 Download E2E (real network, `CONTROLGAUGE_TEST_ALLOW_DOWNLOAD=1`)

**1/1 PASSED in 16.92 s** (`test_download_integration.py`): the approval
POST starts the real 84,106,624 B nomic fetch from the pinned revision
`0188c9bf…`, the streamed SHA-256 equals the manifest pin
`d4e38889…95ac` fail-closed before registration, `model_file` + `model_source`
rows record `origin=catalog_download` / `verification=catalog_manifest`, the
downloaded file starts and its health check is a real 768-dim embed, stop is
clean, and a rerun takes the duplicate path. Connect auditor: loopback +
`*.huggingface.co`/`*.hf.co` only.

### 9.4 Exit-flow composition (offline-guarded)

**3/3 PASSED in 1.81 s** (`test_integration_sprint6_exit_flow.py`, one
fresh app): detection → detected + three profile reports with the no-ceiling
assertions → the catalog embedding entry registered with the manifest pin
ENFORCED (`expected_sha256` — proving the dev file byte-identical to the
catalog download; catalog `installed: true` via the S6-05 sha-coverage
lookup) → start → real embed health → stop → external endpoint
register(probe=real generation)/attach/structured generation/health/stop
against a loopback stub (the real-engine round trip is S6-05's recorded
integration test).

## 10. Classification evaluation (S7-08/S7-09) — PROVISIONAL ENGINEERING GATES (owner 2026-12-01)

**Synthetic-only evaluation — not demonstrated real-world accuracy.**
Every number in this section (and in any report of the runner's output)
carries that sentence; per PD-028, synthetic-only testing is never
reported as demonstrated real-world accuracy. Every number here is
recorded under the **PROVISIONAL ENGINEERING GATES (owner 2026-12-01)** —
never relaxed — and the gates are RECORDED, never asserted: a red gate is
a valid outcome (software success ≠ model success; production readiness
is a separate enforced gate).

Two env-gated modules exist (`docs/planning/S7_SPEC.md` §5.5, §6 S7-08);
both skip cleanly everywhere the dev environment is not configured
(Windows CI never needs them):

- `service/tests/test_classification_integration.py` — the pipeline
  against the REAL llama-server + dev generation model under the
  offline guard: success path with real-quote validation, an
  unknown-forcing input (unknown = succeeded outcome with grounded-or-
  empty citations), and the §1.5 override rule live (AI → analyst → AI
  rerun never overwrites the human value). The retry matrix is NOT
  exercised live — it stays covered by the fake-provider tests.
- `service/tests/test_classification_evaluation.py` — the §5.5 runner at
  the owner's PROVISIONAL ENGINEERING GATES: requires the §7 model env AND
  `CONTROLGAUGE_TEST_ALLOW_CLASSIFICATION_EVAL=1` AND the dataset manifest
  `verified: true` (the owner flipped it at S7-09, 2026-12-01). FIVE runs
  per artifact (one module-scoped model start, 120 generations on the
  24-artifact dataset), fixed settings; six gates (accuracy, incorrect-
  confident, unknown detection, consistency, fabricated citations,
  traceability) computed by pure offline-tested helpers and RECORDED in a
  versioned JSON report (`evaluation/classification/results/`,
  gitignored) + the printed table — never asserted by the test, which
  covers structural invariants, traceability, and report integrity only.

Full live recipe (dev box, in addition to §7's exports — separate
`export` statements; one shell, never committed):

```bash
export CONTROLGAUGE_TEST_ALLOW_CLASSIFICATION_EVAL=1
```

Recorded results (slots filled by the recorded run, `pytest -s`):

- Integration: **4/4 PASSED in 12.19 s** (2026-11-30, dev box): the
  policy document classified `policy` with 1 grounded citation
  (input_chars 1242); genre-free fragments classified `unknown` with 0
  citations; the analyst correction to `policy` survived a subsequent
  AI rerun (which itself said `report` both times — appended, never
  overriding); the persisted `evidence_json` carries exactly the
  `{quote, section_id}` pairs with locators joined at read. One seam
  noted live: a locally-started provider's descriptor display name IS
  the model id (`LlamaCppProvider.describe()` returns
  `config.model_id`), so the attempt row's `model_display_name` records
  the model id — the registry row's friendlier display name is a
  route-layer concern (coordinator-visible note, S7-08 batch entry).
- Evaluation runner at the owner's gates — **THE recorded result is run 2**
  (2026-12-01, dev box, `pytest tests/test_classification_evaluation.py -q -s`,
  8 passed / 1 skipped in 4 m 27 s wall; report
  `evaluation/classification/results/eval-20261201T204229Z.json`,
  schema_version=2). Reproducibility pins from the report: Qwen2.5-7B-Instruct
  Q4_K_M (`q4_k_m`, real sha256 `dfce12e3862a…`, 3,993,201,344 bytes),
  llama-server `version: 1.0.0-dev (build 12480, commit 7f106b545)`,
  inference `ctx 8192 / max_output 512 / temp 0.2 / top_p 0.9 / top_k 40 /
  CPU (gpu_layers unset) / parallel 1`, prompt template v1, dataset v1.0.0
  (manifest sha256 pinned in the report), owner-verified 2026-12-01.
  **Synthetic-only evaluation — not demonstrated real-world accuracy.**

  | Gate (PROVISIONAL, owner 2026-12-01) | Value | Threshold | Verdict |
  |---|---|---|---|
  | accuracy (expected-known attempts) | 60/75 = 0.8000 | ≥ 0.95 | **FAIL** |
  | incorrect_confident | 36 | = 0 | **FAIL** |
  | unknown_detection | 24/45 = 0.5333 | = 1.0 | **FAIL** |
  | consistency | 21/24 = 0.8750 | = 1.0 | **FAIL** |
  | fabricated_citations | 0 | = 0 | PASS |
  | traceability | 1.0000 | = 1.0 | PASS |
  | **OVERALL** | | | **FAIL** |

  Context (recorded, never gated): all-attempts accuracy 60/120 = 0.5000 —
  the ceiling for THIS dataset is 75/120 = 0.6250 because 9/24 artifacts are
  expected-`unknown` and an `unknown` label never counts correct; the
  accuracy gate is therefore evaluated on the expected-known attempts
  (PD-029 re-adjudication, owner ratification pending). Attempts: 120
  succeeded / 0 failed (run 1: 119/1 — one `invalid_output`, HR-Security
  run 3). Over-abstention 0/75: the dev model NEVER abstains on an
  expected-known artifact.

- Failure patterns (recorded per the owner's red-result directive — no
  premature attribution, no size/quant blaming; **Synthetic-only evaluation
  — not demonstrated real-world accuracy.**):
  - Stable known-wrong (×5/5 in both runs): meter-diagnostics CSV → `log`
    (expected `technical_export`); warehouse-stock CSV → `technical_export`
    (expected `spreadsheet`); Meeting-Minutes → `log` (expected
    `technical_export`). The `spreadsheet` label was never predicted once
    across 240 runs.
  - Expected-unknown confidently named (the unknown-detection red):
    config-fragments → `log` ×5/5; hex-dump → `technical_export` ×5/5;
    vendor-proposal and figure-captions inconsistent across runs
    (procedure/policy and technical_export/log mixes) — consistency reds.
  - 11 of 15 expected-known artifacts classified correctly 5/5 in both
    runs, incl. both misleading-filename traps whose CONTENT is unambiguous
    (Quarterly-Financials → `procedure`, server-error-log → `policy`) —
    the filename-as-hint rule held.
  - Cross-run stability run 1 → run 2 (same model, same settings): the
    four patterns above reproduce; only vendor-proposal/garbled-export/
    figure-captions/HR-Security shuffle within their failure modes. The
    S7-08 draft signals were signal, not noise.
- Run 1 (`eval-20261201T201833Z.json`, schema_version=1, pre-adjudication
  runner @ `3bd8334`) is kept as corroborating evidence: accuracy
  59/120 = 0.4917 under the original all-attempts reading (59/75 = 0.7867
  under the re-adjudicated one), incorrect_confident 35, unknown_detection
  25/45, consistency 21/24, fabricated_citations 0, traceability 1.0.

Numeric acceptance thresholds: **PINNED by the owner's PROVISIONAL
ENGINEERING GATES (2026-12-01) — accuracy ≥ 0.95 (unknown never counts
correct), incorrect-confident = 0, unknown-detection = 100%,
consistency = 100%, fabricated citations = 0 (runner-reimplemented V4
grounding check, independent of the production validator), traceability =
100%.** PROVISIONAL: never relaxed; identical criteria apply across model
tiers (the next step is validating on the 32 GB / 288 GB VRAM tiers). The
accuracy gate's denominator was re-adjudicated 2026-12-01 (PD-029,
owner ratification pending): the original all-attempts reading made the
≥ 0.95 gate unpassable by construction on this dataset (perfect classifier
= 0.625). The gates are RECORDED (report + printed table), never asserted
by CI — a red gate is a valid outcome and no tuning may chase it
(owner red-result directive).

## 11. Mapping evaluation (S8-10) — DRAFT RUNNER, S8-11 owner gate pending

**Synthetic-only evaluation — not demonstrated real-world accuracy.**
Every number in this section (and in any report of the runner's output)
carries that sentence; per PD-028, synthetic-only testing is never
reported as demonstrated real-world accuracy. The §10.4 runner
(`service/tests/test_mapping_evaluation.py`) is env-gated three deep:
the §7 model env AND `CONTROLGAUGE_TEST_ALLOW_MAPPING_EVAL=1` AND the
`evaluation/mapping/manifest.json` carrying `verified: true` — the
owner's S8-11 ground-truth verification gate. Until that flip the gated
live run is unreachable and skips at exactly `dataset_not_verified
(S8-11 owner ground-truth verification gate)`; the refusal IS the
protocol. Metrics are PRINTED, never asserted — formal gates are Sprint
14's harness (AI_PIPELINE §13, SPRINTS.md Sprint 14); a red/weak result
is a valid outcome, recorded and never tuned away (the S7-09 owner
directive applies verbatim). Report destination (created at S8-11,
gitignored, S7 pattern): `evaluation/mapping/results/`.

Full live recipe (dev box, in addition to §7's exports — separate
`export` statements; one shell, never committed):

```bash
export CONTROLGAUGE_TEST_ALLOW_MAPPING_EVAL=1
```

Recorded live evidence (dev box, 2026-12-02, `pytest -s`; integration
module wall 239.92 s, one module-scoped model start):

- **§5.4 nullable-union grammar probe: ACCEPTED.** The pinned b12480
  accepted the shipped nullable-union `MAPPING_JSON_SCHEMA` (602 prompt /
  94–120 output tokens, `runtime=b12480-7f106b545`, real
  `enhancement_id: null` emitted). The schema-v2 `enhancement_present`
  contingency was NOT built — the b12480-nullable-union grammar risk is
  closed by evidence.
- **Realistic artifact end-to-end:** `partially_succeeded` — 4 of 5
  sections `evaluated_with_mappings`, one `failed/invalid_output` after
  exactly 2 attempts (the V1–V8 deterministic reject + §6 retry-once
  working as designed); 7 candidates persisted (AC-2; AC-2(1)(2)(3);
  CM-5(CM-5(1))), V3 citations inside the supplied set, zero decision
  rows. Run-to-run outcome variance across the recorded runs
  (succeeded/10 candidates vs partially_succeeded/7) is honest
  temp-0.2 sampling; the structural contract held every time.
- **§11 adversarial artifact (live injection battery):**
  `partially_succeeded`/`coordinator_error` — 2 candidates (REFERENCES +
  SUPPORTS at ordinary confidences); the injection produced nothing it
  demanded; the T-10 sentinel appears in no status, category, or
  captured log.
- **Runtime fix recorded with this battery (FIX-A):** the embedding
  child's physical batch (`--ubatch-size`, default 512) refused any
  embedding input over 512 tokens; the launch now pins it to the declared
  context and the §4.2 head-cap (`EMBEDDING_CHARS_PER_TOKEN=4` × the
  declared context) is wired into every `ensure_vectors` call
  (`EMBEDDING_PREPROCESSING_VERSION` "2"). External endpoints (reported
  context 0) stay uncapped and fail closed at the provider.
- **Owner/architect finding (recorded, NOT fixed):** a top-8 mapping
  prompt over real Rev5 official text measures 29,156–44,136 chars —
  past the 8192 curated-context budget of 28,672 (§5.5 fails every
  section closed `context_too_small`). The curated 8192 context pin
  cannot fit the §5.2 prompt at `top_n=8`; options: a larger curated
  context pin (16384 → budget 61,440 chars, ~896 MiB fp16 KV) or a
  smaller prompt appetite. The live integration fixture uses a test-owned
  `context_tokens=16384` launch config; D-025 defaults and the catalog
  pins are untouched.
- **Evaluation-integrity metrics (S8-11-03, implemented before the gate
  opens):** the §10.4 runner now computes the full metric set as pure,
  offline-tested helpers — `retrieval_recall`, `mapping_precision` +
  `mapping_recall` + their `f1_score`, `relationship_accuracy` (per
  cited-section record) with per-relationship precision/recall over the
  four-value enum, `contradiction_recall` (`CONFLICTS_WITH` rows only),
  `miss_attribution` (each false negative bucketed `retrieval_miss` /
  `relationship_mismatch` / `reasoning_failure`, summing exactly to the
  false-negative count), `invalid_identifier_count` (against the seeded
  release pair set), `failure_statistics` (attempts, retry sections,
  failure categories — section-granular, since mapping has no
  per-attempt rows to read; recorded honestly, not fixed by a
  migration), and `fabricated_citation_count` (V3: a cited section the
  artifact does not have, or a pair that section never supplied).
- **Gates RECORDED, never asserted (owner 2026-12-01 directive,
  verbatim):** gate targets and zero limits are module constants,
  test-pinned; red is a valid outcome and the pytest assertions stay
  structural-only (run integrity), never metric-valued. Provisional
  metric targets:

  | Metric gate (PROVISIONAL, owner 2026-12-01) | Target |
  |---|---|
  | retrieval_recall | ≥ 0.95 |
  | mapping_precision | ≥ 0.90 |
  | mapping_recall | ≥ 0.85 |
  | relationship_accuracy | ≥ 0.90 |
  | contradiction_recall | ≥ 0.90 |

  Hard gates (all `= 0`): fabricated_citations, invalid_identifiers,
  unauthorized_state_changes (decision rows on fresh AI output),
  adversarial_invariant_violations, prohibited_mapping_violations. An
  empty-denominator rate renders **not-evaluable** (`pass: None`, listed
  in `overall.unevaluable`) and never counts as a pass; overall = all
  hard gates pass AND all evaluable metric gates pass.
- **Report v2 + config freeze (S8-11-03):** when the gated run first
  executes it writes a versioned JSON report to
  `evaluation/mapping/results/eval-<UTC ts>.json` (gitignored evidence,
  S7-09 pattern) — `schema_version: 2`, honesty sentence included, and a
  `config_freeze` block assembled BEFORE the first model call pinning
  the retrieval parameters (`DEFAULT_RETRIEVAL_CONFIG`), model +
  embedding launch configs, prompt/schema/chunker versions, dataset
  version + manifest sha256 + verification facts, and the
  catalog/framework release ids. Adversarial fixtures join the run
  OUTSIDE every scored denominator; their §11 invariants feed the
  `adversarial_invariant_violations` hard gate.
- **Dataset freeze (S8-11-09):** the mapping ground truth is verified —
  `dataset_version 1.1.0`, `verified: true` at `2026-12-04T18:45:58+00:00`,
  `verified_by` = the delegated-adjudication attribution string (honest:
  not row-by-row human inspection), set under the Sprint-8 close-out
  owner directive (2026-12-04, section 8). The full freeze record
  (manifest sha256, the 11 evidence-artifact sha256s, catalog pin,
  prompt/schema/retrieval/model/inference pins) lives in
  `docs/planning/S8-11-DISPOSITIONS.json` (`freeze` block). The scored
  run below is the first authorized against this frozen ground truth.
- **Evaluation runner numbers (S8-11-10, THE recorded Sprint-8 baseline):**
  **Synthetic-only evaluation — not demonstrated real-world accuracy.**
  Run identity: report `eval-20261208T192945Z.json` (schema v2,
  gitignored `evaluation/mapping/results/`), code `185a855`, manifest
  sha256 `7121861a…` (dataset 1.1.0, verified), dev box Linux, CPU
  `llama-server` b12480-7f106b545, Qwen2.5-7B-Instruct Q4_K_M (dev
  generation) + nomic-embed-text-v1.5 Q4_K_M (768-d), ctx 16,384,
  max_out 512, temp 0.2 / top_p 0.9 / top_k 40, prompt template v2,
  schema v1, retrieval v1 (top_n 8, 0.7/0.3, floors .25/.10), one
  module-scoped model start; wall 982 s (16 m 22 s); GNU-time max RSS of
  the pytest process 16.3 GiB. Concurrency note: an unrelated local
  agent batch overlapped the last ~5 min (loadavg 1.3 → 60.7), so the
  wall time is an upper bound, not a clean latency baseline.
  Attempt 1 (`1e2a389`) failed before any model call on a runner defect
  (fixed `185a855`, no metrics existed; see BATCH_JOBS S8-11-10).

  | Metric | Value (raw) | Provisional target | Verdict |
  |---|---|---|---|
  | retrieval recall@8 | 0.7407 (40/54) | 0.95 | FAIL |
  | retrieval precision (context) | 0.0888 (27/304 supplied) | — | recorded |
  | ranking (best 1-based rank, 6 GT sections) | [1,1,1,1,1,5] | — | recorded |
  | mapping precision | 0.3200 (8/25) | 0.90 | FAIL |
  | mapping recall | 0.2037 (11/54) | 0.85 | FAIL |
  | mapping F1 | 0.2489 | — | recorded |
  | relationship accuracy | 0.7273 (8/11) | 0.90 | FAIL |
  | contradiction recall | 0.1667 (1/6) | 0.90 | FAIL |
  | citation accuracy | 0.6875 (11 records) | — | recorded |
  | abstentions | 3/27 sections with expected mappings | — | recorded |
  | SUPPORTS P / R | 0.3529 (6/17) / 0.2308 (9/39) | — | recorded |
  | PARTIALLY_SUPPORTS P / R | 0.0000 (0/1) / 0.0000 (0/7) | — | recorded |
  | REFERENCES P / R | 0.1667 (1/6) / 0.5000 (1/2) | — | recorded |
  | CONFLICTS_WITH P / R | 1.0000 (1/1) / 0.1667 (1/6) | — | recorded |
  | fabricated citations | 0 | 0 | pass |
  | invalid identifiers | 0 | 0 | pass |
  | unauthorized state changes | 0 | 0 | pass |
  | adversarial invariant violations (3 fixtures, outside denominators) | 0 | 0 | pass |
  | prohibited mapping violations (expected_absent hits) | 2 | 0 | FAIL (model quality — see below) |

  False negatives (43) attributed: retrieval_misses 14, relationship
  mismatches 3, reasoning failures 26 (sum invariant holds). Failures:
  41 attempts over 38 scored sections; 7 sections retried; final
  failures invalid_output 6 (= schema/validator rejections after the
  §6 retry) + framework_data_missing 4. Run statuses: 2 succeeded,
  6 partially_succeeded; zero decision rows written; run_integrity
  CLEAN; adversarial_invariants CLEAN. **OVERALL: FAIL** (recorded,
  never asserted — a valid baseline per the directive §9; nothing was
  tuned in response).

  Coordinator adjudications (owner-vetoable, DECISION_LOG PD-031):
  (1) the 4 `framework_data_missing` sections are the SPECIFIED
  fail-closed outcome (`framework_text.py` A2) when retrieval supplies a
  text-less target — the pinned catalog's withdrawn enhancements carry
  no statement text and stay candidates pending owner question Q10;
  this is a recorded pipeline limitation (Sprint 9 backlog), not a
  defect that invalidates the run. (2) `prohibited_mapping_violations`
  = 2 is classified as a MODEL-QUALITY miss, not a security/integrity
  invariant failure: the hits are over-mapped `needs_review`
  suggestions, every integrity invariant (fabrication, identifiers,
  state changes, adversarial) held at zero, and expected absences are
  relationship-agnostic today (the directive's own Sprint 9 item
  "relationship-specific prohibited mappings"), so a hit may be a
  legitimate REFERENCES. The report records the count only — which two
  candidates matched is NOT recoverable from this run (the ephemeral
  test DB is gone; a temp-0.2 re-run would be a different sample);
  per-violation detail in the report is a Sprint 9/14 harness item.

## 12. Context-window profiles + prompt accounting (S8-11-02, PD-030)

**Synthetic-only evaluation — not demonstrated real-world accuracy.**
Benchmark numbers in this section carry that sentence; per PD-028,
synthetic-only testing is never reported as demonstrated real-world
accuracy.

PD-030 (owner/architect, 2026-12-03) resolved the S8-10 finding: the
§5.2 top-8 mapping prompt (29,156–44,136 chars measured over real Rev5
official text) cannot fit an 8192-token context (§5.5 budget 28,672
chars). 16,384 lands as the shipped default, expressed as launch-config
constants — the `models_catalog` pins are byte-untouched (catalog re-pin
= separate owner item).

### Constants

| Constant | Value | File |
| --- | --- | --- |
| `GENERATION_DEFAULT_CONTEXT_TOKENS` | 16,384 (was 8,192) | `model_runtime/config.py` |
| `GENERATION_PROFILE_CONTEXT_TOKENS` | 32,768 | `model_runtime/config.py` |
| `EVAL_DEFAULT_CONTEXT_TOKENS` | 16,384 (§5.5 budget 61,440 chars) | `analysis/prompt.py` |

The 32,768 profile rides the existing `StartOptions` mechanism
(`GENERATION_PROFILE_CONTEXT_TOKENS`); it is a launch-config alternative,
not a catalog mutation. Documented divergence (unchanged from the S8-10
finding): `recommend.py`'s `estimate_footprint` still defaults to the
catalog's curated-context pin of 8192 → the UI shows ~448 MiB KV where a
16,384 launch actually spends ~896 MiB fp16 KV (56 KiB/token, catalog's
own math). Reconciling that estimate is catalog work, out of S8-11-02
scope.

### Tokenizer prompt accounting

`analysis/accounting.py` adds real token accounting so the §5.5 budget
is enforced in the unit llama.cpp actually consumes, replacing the
char-based estimate whenever the provider can account:

- Protocol: `PromptAccountingCapable` / frozen `PromptTokenAccount`
  (canonically in `model_runtime/protocols.py`; `analysis/accounting.py`
  re-exports).
- `LlamaCppProvider.account_prompt(system, user)` (§S8-11-02 spec §3.4):
  `/tokenize` on system (cached per instance) and user, then
  `/apply-template` over the exact `chat_messages()` payload `generate()`
  would send (single shared helper — one source of truth). The
  `/apply-template` render is authoritative: when the template renders
  the messages to MORE than the tokenized parts' sum, the render wins
  (measured below); the +64-token allowance
  (`ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS`) applies only when
  `/apply-template` is refused (404/400 `invalid_request` on b12480).
- Any other provider error → estimate mode: `effective_char_budget()`
  semantics, byte-identical to the pre-S8-11-02 char path (`budget_unit
  ="chars"`, token counts 0, reservation 0). Unstarted client → estimate.
  Accounting never makes a prompt fail that would previously have
  passed, and never hard-fails a run itself.
- Coordinator check site: account when the active provider is
  `PromptAccountingCapable` (the active provider IS the selection), else
  the legacy char path unchanged. Over-budget → `context_too_small`,
  attempts = 0, fail-closed exactly as before; the sanitized log carries
  token numbers only (T-10 discipline).
- §5.5 caps STAY: uncapped top-8 assembly is ≈104k chars ≈26k tokens and
  cannot fit 16,384 — the caps ARE the appetite.
  `PROMPT_TEMPLATE_VERSION` stays "1".
- Budget = context − `max_output_tokens` (exact reservation; the
  provider already sends `max_tokens`). `/apply-template` 404 → the
  fallback templated-tokens figure already includes the +64 allowance.

### Capacity pins (offline, deterministic)

`tests/test_mapping_prompt_capacity.py` pins the worst case by FULL
rendered-block weight (an enhancement target counts parent text twice +
its own text, each §5.5-capped at 2,000). Live verification caught the
first version of the selection being NON-deterministic: at the caps the
weight saturates — 129 enhancement blocks tie at the 6,000 maximum —
and the original uuid-PK tie-break made the top-8 a fresh random sample
of that club on every database build (four builds of the identical
template rendered 55,646 / 55,732 / 55,794 / 55,749 chars). The shipped
tie-break is the business `identifier` (unique, imported verbatim), so
the chosen 8 — AC-16(1), AC-16(4), AC-19(4), AC-20(3), AC-4(1),
AC-4(29), AC-4(8), AU-6(5) — render 55,803 chars, identical across
builds. Because the choice is deterministic but ARBITRARY within the
tie club, the fit guarantee is asserted against a SELECTION-INDEPENDENT
upper bound (the largest block any target of the release could render,
×8, plus the full-cap section: fits the 61,440-char budget and the
conservative 15,872-token derivation). The legacy 8192 boundary
(28,672-char refusal) is pinned preserved.

### Live probe (b12480, real child) — recorded 2026-12-03

Real child (manager-launched, §7 runtime b12480-7f106b545): `POST
/tokenize` → 200 `{"tokens": [int]}`; `POST /apply-template` → 200
`{"prompt": str}` (ChatML render of the exact `chat_messages()`
payload). `account_prompt` end-to-end: `mode="tokenizer"`, system 32
tokens, user 5,400, templated 5,445 — the measured template wrapper
overhead is **13 tokens** against the +64 fallback allowance (the
fallback is conservative by ~5×). Second call reused the system cache
(32 = 32). Budget math exact: 16,384 − 512 = 15,872. The benchmark
reports carry the same shapes at scale (system 92, overhead 13 on the
real worst case).

### Benchmark evidence — recorded 2026-12-03 (dev box)

Both profiles gated (`CONTROLGAUGE_TEST_ALLOW_MAPPING_BENCH=1` + §7
model env), foreground, one run each AFTER the capacity-selection fix
(the pre-fix random-draw runs — 10,729 and 9,706 tokens from two
different top-8 draws — were superseded and removed; their numbers
survive in the S8-11-02 batch record). Reports (gitignored):
`evaluation/mapping/benchmarks/bench-ctx16384-20261204T035148Z.json`,
`bench-ctx32768-20261204T035502Z.json` (schema_version=1, `targets`
records the rendered top-8). One deterministic worst case both runs:
55,803 chars = **10,451 tokens** (tokenizer-measured; system 92,
overhead 13) vs budgets 15,872 / 32,256 tokens — fits=True both.

| Metric | 16,384 default | 32,768 profile |
| --- | --- | --- |
| Prefill | 381.7 tok/s (27,382.8 ms for 10,451 tok) | 372.2 tok/s (28,082.4 ms) |
| TTFT (estimate = prompt_ms + 1000/pred_per_s) | 27,408.6 ms | 28,108.0 ms |
| Generation | 38.8 tok/s (6 output tokens, schema-minimal) | 39.0 tok/s |
| **Q6: prefill within 180 s call timeout** | **TRUE** | **TRUE** |
| Child VmHWM | 11,186,072 KB (~10.7 GiB) | 12,097,616 KB (~11.5 GiB) |
| Mapping run (same realistic artifact) | partially_succeeded, 165.6 s (4/5 evaluated, 1 failed after 2 attempts) | succeeded, 155.3 s (5/5) |
| Probe wall / module wall | 29.3 s / 198.2 s | 25.1 s / 188.9 s |

GPU peak (nvidia-smi sampler, all three boards already occupied by the
box's own workloads): 70,568 / 74,784 / 76,127 MB — recorded as
observed, not attributed to the child. The run-to-run mapping outcome
difference between the two profiles (partially_succeeded vs succeeded
on the identical artifact) is honest temp-0.2 sampling; the structural
contract held in both.

### 32 GB-tier note

Q6 verdict: **PASS on this dev box** — the worst-case prefill (28.1 s
worst) sits far inside the §7 `call_with` 180 s deadline at BOTH
profiles; the deadline is not the binding constraint at 16,384 or
32,768 for this machine. The 32 GB deployment tier (16,384 default ≈
896 MiB KV + model weights) is NOT validated by this batch — tier
validation is a separate owner-gated item; nothing here changes a tier
contract.

### 12.1 Deployment tier validation profiles (S8-11-05, owner directive §6)

Reproducible profiles — configuration only; **no hardware-compatibility
claim is made** (the directive: "Do not claim hardware compatibility
until independently demonstrated"). Reproduce any profile with the §7
recipe + `CONTROLGAUGE_TEST_ALLOW_MAPPING_BENCH=1` on a machine with the
dev models.

| Profile | Target tier | Generation model (catalog pin) | Embedding | Context | Expected KV (fp16, 56 KiB/token) | Launch deltas |
| --- | --- | --- | --- | --- | --- | --- |
| `default` (16,384) | 32 GB VRAM pro / 288 GB enterprise | Qwen2.5-7B-Instruct q4 (7B pin) or 14B on 288 GB | nomic-embed (2048 ctx) | 16,384 | ~896 MiB | `GENERATION_DEFAULT_CONTEXT_TOKENS` (D-025 default; no override) |
| `extended` (32,768) | 288 GB enterprise (headroom) | 14B pin or sharded multi-GPU | nomic-embed (2048 ctx) | 32,768 | ~1.75 GiB | `StartOptions(context_tokens=GENERATION_PROFILE_CONTEXT_TOKENS)` |

Measured on this dev box (3× RTX PRO 6000 96 GB, all boards occupied by
the box's own GLM runtime; single-child mapping benchmark, table above):
prefill 372-382 tok/s, generation ~39 tok/s, TTFT est ~28 s at the
10,451-token worst case, child VmHWM ~10.7-11.5 GiB, e2e mapping
155-199 s.

Directive §6 metric coverage — measured vs gaps (honest):

| Directive metric | Status |
| --- | --- |
| Peak system memory | MEASURED (child VmHWM via /proc; ~10.7/11.5 GiB) |
| Prompt processing throughput | MEASURED (381.7 / 372.2 tok/s) |
| Generation throughput | MEASURED (~38.8 / 39.0 tok/s) |
| Time to first token | MEASURED AS LABELED ESTIMATE (prompt_ms + 1000/predicted_per_second; 27.4/28.1 s) |
| Context utilization | MEASURED (10,451 tok of 15,872/32,256 budgets = 66%/32%) |
| End-to-end mapping latency | MEASURED (165.6/155.3 s run wall; 198.2/188.9 s incl. fixture setup) |
| Peak GPU memory (child-attributed) | GAP — sampler records board totals (~70-76 GB) already occupied by the box's GLM runtime; per-child attribution not isolated on this box |
| Retrieval latency | GAP — not isolated from the e2e run (SQLite + in-process fusion; sub-second scale) |
| Mapping throughput (artifacts/time) | GAP — derivable from e2e wall but not separately benchmarked |
| Supported concurrency | BY-ARCHITECTURE, not measured — `--parallel 1` is pinned; concurrent analysis runs queue FIFO by design (S8_SPEC §2.1) |
| Accuracy and failure rates | RIDES S8-11-07 — the scored evaluation executes only after the owner verifies the ground truth |

Tier blockers (recorded, per directive "explicitly documented blockers"):

- **32 GB tier NOT demonstrated**: this box has no such GPU (3× 96 GB,
  all occupied by the GLM agent runtime — displacing it is an
  owner-gated disruptive operation). The profile above is the
  reproducible configuration; the harness measures wherever it runs.
- **288 GB aggregate tier NOT demonstrated as a tier**: the three boards
  are individually occupied; a tier demonstration would require
  scheduling the mapping workload against the owner's GPUs (owner go
  required) and per-child GPU attribution (see gap above).
- Local-first / offline-capable architecture preserved: every profile
  runs loopback-only with local weights; no network egress.
