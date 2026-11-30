"""Sprint 7 artifact classification — domain core (S7_SPEC §3).

Pure functions and fixed contracts only: the closed taxonomy and its
prompt definitions, bounded deterministic input assembly, the prompt
template, the response JSON schema, and the rules V1–V5 validator. The
pipeline service (`ClassificationService`) and the API routes arrive with
S7-04/S7-05 and join these exports then.
"""

from .errors import ClassificationError

__all__ = ["ClassificationError"]
