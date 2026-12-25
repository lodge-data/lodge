"""Governors for tests that exercise table readers directly."""

from __future__ import annotations

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.scope import TableAccessScope


def system_governor() -> ReadGovernor:
    """Reads everything, as a reviewed system worker job does."""
    return ReadGovernor(TableAccessScope("system"), frozenset())


def viewer_governor(visible=(), cleared=(), hidden=frozenset()) -> ReadGovernor:
    return ReadGovernor(TableAccessScope.viewer(visible, cleared), frozenset(hidden))
