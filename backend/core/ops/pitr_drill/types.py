"""Shared PITR restore drill result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class VerifyCheck:
    """One named verification check and its outcome."""

    name: str
    passed: bool
    detail: Optional[str] = None


@dataclass
class VerifyResult:
    """Aggregate result for restored database verification."""

    passed: bool = False
    alembic_revision: Optional[str] = None
    user_count: Optional[int] = None
    project_count: Optional[int] = None
    document_count: Optional[int] = None
    error: Optional[str] = None
    checks: list[VerifyCheck] = field(default_factory=list)
