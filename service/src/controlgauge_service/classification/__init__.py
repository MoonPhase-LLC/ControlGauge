"""Sprint 7 artifact classification (S7_SPEC §3).

The closed taxonomy and its prompt definitions, bounded deterministic
input assembly, the prompt template, the response JSON schema, the rules
V1–V5 validator, and the pipeline service with its attempt records. The
API routes (`routes/classification.py`) arrive with S7-05.
"""

from .errors import ClassificationError, ClassificationGuardError
from .service import (
    ClassificationAttemptRecord,
    ClassificationEvidence,
    ClassificationService,
)

__all__ = [
    "ClassificationAttemptRecord",
    "ClassificationError",
    "ClassificationEvidence",
    "ClassificationGuardError",
    "ClassificationService",
]
