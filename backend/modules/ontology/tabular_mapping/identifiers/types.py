"""Shared types for tabular identifier claim extraction."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TabularIdentifierClaimSpec:
    namespace_name: str
    column: str
    confidence: float
    # True when the spec was auto-derived from ``identity_columns``
    # rather than declared in ``identity_resolution.identifier_claims``.
    # Inferred specs are best-effort: an unregistered namespace drops
    # the spec instead of failing the mapping, because an identity
    # column (e.g. ``customer_number``) is not necessarily a
    # real-world identifier namespace.
    inferred: bool = False
