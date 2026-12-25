"""Keep model prediction projections under their pipeline's identity checks."""

from __future__ import annotations

import uuid
from collections import defaultdict, deque
from typing import Any

from sqlmodel import Session, col, select

from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.lineage import mapping_dependency_ids


def prediction_table_ids(
    session: Session, *, project: Project, table_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """Identify prediction outputs without relying on mutable table names or mapping metadata."""
    if not table_ids:
        return set()
    found: set[uuid.UUID] = set()
    ids = list(table_ids)
    for offset in range(0, len(ids), 5000):
        statement = (
            select(col(ModelRun.output_datatable_id))
            .where(col(ModelRun.project_id) == project.id)
            .where(col(ModelRun.tenant_id) == project.tenant_id)
            .where(col(ModelRun.run_kind) == "batch_predict")
            .where(col(ModelRun.output_datatable_id).in_(ids[offset : offset + 5000]))
        )
        found.update(table_id for table_id in session.exec(statement).all() if table_id is not None)
    return found


def is_prediction_mapping(config: dict[str, Any]) -> bool:
    """Retain the safeguard for prediction-derived tables and removed runs."""
    return bool(config.get("template_mapping_id") or config.get("prediction_input"))


def waiting_dependents(
    snapshots: list[dict[str, Any]],
    prediction_ids: set[uuid.UUID],
    references: dict[uuid.UUID, uuid.UUID],
) -> set[uuid.UUID]:
    """Hold transitive dependents until a stale prediction target is applied."""
    dependents: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for row in snapshots:
        for dependency in mapping_dependency_ids(row["mapping_config"]):
            dependents[references.get(dependency, dependency)].append(row["mapping_id"])
    blocked = set(prediction_ids)
    queue = deque(prediction_ids)
    while queue:
        for dependent in dependents[queue.popleft()]:
            if dependent not in blocked:
                blocked.add(dependent)
                queue.append(dependent)
    return blocked - prediction_ids
