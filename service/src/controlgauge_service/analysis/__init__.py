"""Sprint 8 evidence-to-control analysis (S8_SPEC §4).

S8-04 lands the retrieval domain core: the framework-text layer (official-
text assembly + the run's target snapshot), the deterministic lexical
scorer, the fusion/floors/top-N scorer with the single-sourced
`RetrievalConfig`, and the D-023 embedding index (config digest,
read-through vector cache, rebuild + purge, pure-Python similarity). The
prompt template, the JSON schema, the deterministic validator, the
coordinator/executor and the run service arrive with S8-05 (spec §4's
package listing); the module seams here are shaped for exactly those
callers.
"""

from .embedindex import (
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
    ensure_vectors,
    load_vectors,
    needed_subjects,
    similarity,
    vector_to_blob,
)
from .framework_text import (
    FrameworkTextError,
    FrameworkTextSnapshot,
    TargetText,
    snapshot_framework_text,
)
from .lexical import STOPWORDS, lexical_score, tokenize
from .retrieval import (
    DEFAULT_RETRIEVAL_CONFIG,
    NEGATIVE_SIMILARITY_CLIP,
    RETRIEVAL_CONFIG_VERSION,
    RetrievalConfig,
    RetrievalResult,
    ScoredTarget,
    retrieve_for_section,
)

__all__ = [
    "DEFAULT_RETRIEVAL_CONFIG",
    "EMBEDDING_INDEX_ERROR_CATEGORIES",
    "EMBEDDING_PREPROCESSING_VERSION",
    "NEGATIVE_SIMILARITY_CLIP",
    "RETRIEVAL_CONFIG_VERSION",
    "STOPWORDS",
    "EmbeddingConfigIdentity",
    "EmbeddingIndexError",
    "EmbeddingIndexStats",
    "FrameworkTextError",
    "FrameworkTextSnapshot",
    "RetrievalConfig",
    "RetrievalResult",
    "ScoredTarget",
    "TargetText",
    "VectorSubject",
    "blob_to_vector",
    "cap_embedding_input",
    "config_digest",
    "cosine_similarity",
    "dot_product",
    "ensure_vectors",
    "lexical_score",
    "load_vectors",
    "needed_subjects",
    "retrieve_for_section",
    "similarity",
    "snapshot_framework_text",
    "tokenize",
    "vector_to_blob",
]
