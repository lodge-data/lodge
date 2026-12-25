"""Errors whose scope is one malformed source row."""

from __future__ import annotations

from backend.modules.ontology.tabular_mapping.common import MappingValidationError


class RowDataError(MappingValidationError):
    """A source value is invalid, but does not invalidate the materialization."""


__all__ = [
    "RowDataError",
]
