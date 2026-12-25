"""Read-only health interpretation for tabular materialization runs."""

from __future__ import annotations

from datetime import datetime

from backend.core.runtime import RunHealth, run_health
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
)


def materialization_run_health(
    run: TabularOntologyMaterializationRun,
    *,
    now: datetime | None = None,
) -> RunHealth:
    """Return the shared lifecycle view used by API reads and recovery."""

    return run_health(MATERIALIZATION_RUN_KIND, run, now=now)


def run_is_stalled(run: TabularOntologyMaterializationRun) -> bool:
    """Return whether current evidence says the run stopped progressing."""

    return materialization_run_health(run).stalled


__all__ = ["materialization_run_health", "run_is_stalled"]
