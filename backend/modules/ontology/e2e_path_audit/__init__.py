"""End-to-end ontology path audit helpers."""

from __future__ import annotations

from typing import Any


def _add_network_findings(*args: Any, **kwargs: Any) -> Any:
    from backend.modules.ontology.e2e_path_audit.audit import _add_network_findings

    return _add_network_findings(*args, **kwargs)


def _add_runtime_budget_findings(*args: Any, **kwargs: Any) -> Any:
    from backend.modules.ontology.e2e_path_audit.audit import (
        _add_runtime_budget_findings,
    )

    return _add_runtime_budget_findings(*args, **kwargs)


def collect_ontology_e2e_path_audit(*args: Any, **kwargs: Any) -> Any:
    from backend.modules.ontology.e2e_path_audit.audit import (
        collect_ontology_e2e_path_audit,
    )

    return collect_ontology_e2e_path_audit(*args, **kwargs)

__all__ = [
    "_add_network_findings",
    "_add_runtime_budget_findings",
    "collect_ontology_e2e_path_audit",
]
