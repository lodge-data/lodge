"""Shared types for quality rule evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from sqlmodel import Session

from backend.models.tables.data_quality_rules import DataQualityRule


@dataclass(frozen=True)
class EvaluationResult:
    outcome: str  # "pass" | "fail" | "error"
    metric: Optional[dict[str, Any]] = None
    message: Optional[str] = None


Handler = Callable[[Session, DataQualityRule, Any], EvaluationResult]
