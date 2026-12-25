"""Surface-matching primitives shared across vocabulary resolution submodules."""

from __future__ import annotations

import re
import uuid
from difflib import SequenceMatcher

from sqlmodel import col

from backend.modules.ontology.vocabulary_resolution.resolution_models import ResolutionCandidate

_NORMALIZE_RE = re.compile(r"[^a-z0-9]+")


def normalize_surface(raw: str) -> str:
    """Return the lookup key used for extracted field/type/predicate surfaces."""

    return _NORMALIZE_RE.sub("_", (raw or "").strip().lower()).strip("_")


def _similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def _tenant_scoped(stmt, column, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(column).is_(None))
    return stmt.where(col(column) == tenant_id)


def _types_compatible(observed: str, declared: str) -> bool:
    declared_norm = declared.lower()
    observed_norm = observed.lower()
    if declared_norm == observed_norm:
        return True
    if declared_norm == "date" and observed_norm in {"datetime", "string"}:
        return True
    if declared_norm == "url" and observed_norm == "string":
        return True
    if declared_norm == "string":
        return True
    return False


def _rank(candidates: list[ResolutionCandidate], limit: int) -> list[ResolutionCandidate]:
    candidates.sort(key=lambda item: (-item.score, item.name))
    return candidates[: max(1, limit)]


def _promote(
    winner: ResolutionCandidate,
    ranked: list[ResolutionCandidate],
    limit: int,
) -> list[ResolutionCandidate]:
    """Put an embedding-fallback winner at the head of the ranked candidates."""

    return [winner, *[c for c in ranked if c.name != winner.name]][: max(1, limit)]
