"""Sprint 8 evidence-to-control analysis (S8_SPEC §4).

S8-04 landed the retrieval domain core: the framework-text layer
(official-text assembly + the run's target snapshot), the deterministic
lexical scorer, the fusion/floors/top-N scorer with the single-sourced
`RetrievalConfig`, and the D-023 embedding index (config digest,
read-through vector cache, rebuild + purge, pure-Python similarity).
S8-05 completes the package: the verbatim prompt template + budgeting
constants, the mapping JSON schema, the deterministic validator (V1-V8),
the coordinator/executor (run lifecycle, retry matrix, restart sweep,
§4.8 identity), the run service (§7.2-§7.5 route actions) and the fixed
error types.
"""

from .accounting import (
    ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS,
    PromptAccountingCapable,
    PromptTokenAccount,
    budget_tokens,
    estimate_account,
    fallback_templated_tokens,
    tokenizer_account,
)
from .coordinator import (
    EVALUATION_CALL_TIMEOUT_S,
    MAX_GENERATION_ATTEMPTS,
    AnalysisCoordinator,
    aggregate_run_status,
    cancel_requested,
    mark_interrupted_runs,
    request_cancellation,
)
from .embedindex import (
    EMBEDDING_CHARS_PER_TOKEN,
    EMBEDDING_INDEX_ERROR_CATEGORIES,
    EMBEDDING_PREPROCESSING_VERSION,
    EmbeddingConfigIdentity,
    EmbeddingIndexError,
    EmbeddingIndexStats,
    VectorSubject,
    blob_to_vector,
    cap_embedding_input,
    config_digest,
    cosine_similarity,
    dot_product,
    embedding_char_budget,
    ensure_vectors,
    load_vectors,
    needed_subjects,
    similarity,
    vector_to_blob,
)
from .errors import (
    ANALYSIS_GUARD_CODES,
    AnalysisError,
    AnalysisGuardError,
    RunStartupError,
)
from .framework_text import (
    FrameworkTextError,
    FrameworkTextSnapshot,
    TargetText,
    snapshot_framework_text,
)
from .lexical import STOPWORDS, lexical_score, tokenize
from .prompt import (
    EVAL_CHARS_PER_TOKEN,
    EVAL_DEFAULT_CONTEXT_TOKENS,
    EVAL_RESERVED_TOKENS,
    EVAL_SECTION_CHAR_CAP,
    EVAL_TARGET_CHAR_CAP,
    PROMPT_TEMPLATE_VERSION,
    SYSTEM_PROMPT,
    SuppliedTarget,
    effective_char_budget,
    render_user_prompt,
)
from .retrieval import (
    DEFAULT_RETRIEVAL_CONFIG,
    NEGATIVE_SIMILARITY_CLIP,
    RETRIEVAL_CONFIG_VERSION,
    RetrievalConfig,
    RetrievalResult,
    ScoredTarget,
    retrieve_for_section,
)
from .rules import MAPPING_VALIDATION_RULES, MappingValidationError, validate_mapping_output
from .schema import MAPPING_JSON_SCHEMA, MAPPING_SCHEMA_VERSION
from .service import AnalysisRunService, AnalystDecisionRecord

__all__ = [
    "ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS",
    "ANALYSIS_GUARD_CODES",
    "DEFAULT_RETRIEVAL_CONFIG",
    "EVALUATION_CALL_TIMEOUT_S",
    "EVAL_CHARS_PER_TOKEN",
    "EVAL_DEFAULT_CONTEXT_TOKENS",
    "EVAL_RESERVED_TOKENS",
    "EVAL_SECTION_CHAR_CAP",
    "EVAL_TARGET_CHAR_CAP",
    "EMBEDDING_CHARS_PER_TOKEN",
    "EMBEDDING_INDEX_ERROR_CATEGORIES",
    "EMBEDDING_PREPROCESSING_VERSION",
    "MAPPING_JSON_SCHEMA",
    "MAPPING_SCHEMA_VERSION",
    "MAPPING_VALIDATION_RULES",
    "MAX_GENERATION_ATTEMPTS",
    "NEGATIVE_SIMILARITY_CLIP",
    "PROMPT_TEMPLATE_VERSION",
    "PromptAccountingCapable",
    "PromptTokenAccount",
    "RETRIEVAL_CONFIG_VERSION",
    "STOPWORDS",
    "SYSTEM_PROMPT",
    "AnalysisCoordinator",
    "AnalysisError",
    "AnalysisGuardError",
    "AnalysisRunService",
    "AnalystDecisionRecord",
    "EmbeddingConfigIdentity",
    "EmbeddingIndexError",
    "EmbeddingIndexStats",
    "FrameworkTextError",
    "FrameworkTextSnapshot",
    "MappingValidationError",
    "RetrievalConfig",
    "RetrievalResult",
    "ScoredTarget",
    "RunStartupError",
    "SuppliedTarget",
    "TargetText",
    "VectorSubject",
    "aggregate_run_status",
    "blob_to_vector",
    "budget_tokens",
    "cancel_requested",
    "cap_embedding_input",
    "config_digest",
    "cosine_similarity",
    "dot_product",
    "effective_char_budget",
    "embedding_char_budget",
    "ensure_vectors",
    "estimate_account",
    "fallback_templated_tokens",
    "lexical_score",
    "load_vectors",
    "mark_interrupted_runs",
    "needed_subjects",
    "render_user_prompt",
    "request_cancellation",
    "retrieve_for_section",
    "similarity",
    "snapshot_framework_text",
    "tokenizer_account",
    "tokenize",
    "validate_mapping_output",
    "vector_to_blob",
]
