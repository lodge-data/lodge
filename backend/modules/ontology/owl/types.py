"""Public OWL import/export types and errors."""

from __future__ import annotations

from dataclasses import dataclass, field


class OwlImportError(ValueError):
    """Raised on malformed / unsupported OWL graphs at import."""


class UnknownConflictPolicyError(ValueError):
    """Raised when the caller supplies an unknown conflict policy."""


@dataclass
class ImportReport:
    """Per-import outcome shape — every section is enumerable so
    the admin UI can render a "what just happened" table."""

    types_created: list[str] = field(default_factory=list)
    types_skipped: list[str] = field(default_factory=list)
    relationships_created: list[str] = field(default_factory=list)
    relationships_skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

__all__ = [
    "ImportReport",
    "OwlImportError",
    "UnknownConflictPolicyError",
]
