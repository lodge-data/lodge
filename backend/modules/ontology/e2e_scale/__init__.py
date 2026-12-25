"""End-to-end ontology scale harness helpers.

Exports resolve lazily so importing leaf modules (for example
``e2e_scale.progress`` from the stress fixture) does not pull the harness in
eagerly and recreate the stress_fixture -> e2e_scale -> harness import cycle.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "HARNESS_PROJECT_NAME_PREFIX",
    "HarnessProjectCleanupOptions",
    "OntologyE2EScaleHarnessConfig",
    "ontology_harness_project_cleanup_report",
    "run_ontology_e2e_scale_harness",
]

_EXPORT_MODULES = {
    "HARNESS_PROJECT_NAME_PREFIX": "backend.modules.ontology.e2e_scale.project_cleanup",
    "HarnessProjectCleanupOptions": "backend.modules.ontology.e2e_scale.project_cleanup",
    "OntologyE2EScaleHarnessConfig": "backend.modules.ontology.e2e_scale.harness",
    "ontology_harness_project_cleanup_report": (
        "backend.modules.ontology.e2e_scale.project_cleanup"
    ),
    "run_ontology_e2e_scale_harness": "backend.modules.ontology.e2e_scale.harness",
}


def __getattr__(name: str) -> Any:
    module_path = _EXPORT_MODULES.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_path), name)
    globals()[name] = value
    return value
