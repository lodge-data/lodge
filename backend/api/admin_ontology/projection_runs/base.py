"""Shared router for admin ontology projection-run routes.

Lives in its own module so ``read``/``purge`` can attach routes with plain
decorators (which the API-surface inventory contract discovers) without a
circular import through ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(
    prefix="/admin/ontology/projection-runs",
    tags=["admin", "ontology"],
)

__all__ = ["router"]
