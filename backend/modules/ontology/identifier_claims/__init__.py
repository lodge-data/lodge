"""Identifier-claim maintenance helpers."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORT_MODULES = {
    "archived_identifier_claim_health": "archive_cleanup",
    "duplicate_source_defined_claim_findings": "source_defined_health",
    "duplicate_source_defined_claim_groups_sql": "source_defined_health",
    "duplicate_source_defined_claim_health": "source_defined_health",
    "missing_identifier_claim_locator_health": "locator_repair",
    "project_with_duplicate_source_defined_claims": "source_defined_health",
    "repair_missing_identifier_claim_locators_for_project": "locator_repair",
    "revoke_archived_uncovered_identifier_claims_for_project": "archive_cleanup",
}


def __getattr__(name: str) -> Any:
    module_name = _EXPORT_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(f"{__name__}.{module_name}")
    value = getattr(module, name)
    globals()[name] = value
    return value

__all__ = sorted(_EXPORT_MODULES)
