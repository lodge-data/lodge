"""Batch asset display-name resolution shared across lineage, provenance, and API."""

from __future__ import annotations

import uuid

from sqlmodel import col, select

from backend.models.assets.kinds import AssetKind
from backend.modules.assets.registry import get_kind


def _operation_label(operation_name: str | None, target_name: str | None) -> str:
    operation = (operation_name or "").strip() or "Ontology operation"
    target = (target_name or "").strip()
    if target:
        return f"{operation}: {target}"
    return operation


def _load_ontology_operation_names(
    session,
    ids: set[uuid.UUID],
) -> dict[tuple[AssetKind, uuid.UUID], str]:
    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.ontology_operations import (
        OntologyOperationRun,
        OntologyOperationTypeDefinition,
    )

    rows = session.execute(
        select(
            OntologyOperationRun.id,
            OntologyOperationTypeDefinition.display_name,
            OntologyOperationTypeDefinition.name,
            Entity.canonical_name,
        )
        .join(
            OntologyOperationTypeDefinition,
            col(OntologyOperationTypeDefinition.id)
            == col(OntologyOperationRun.operation_type_id),
            isouter=True,
        )
        .join(
            Entity,
            col(Entity.id) == col(OntologyOperationRun.target_entity_id),
            isouter=True,
        )
        .where(col(OntologyOperationRun.id).in_(list(ids)))
    ).all()
    return {
        (AssetKind.ONTOLOGY_OPERATION, row_id): _operation_label(
            display_name or type_name,
            target_name,
        )
        for row_id, display_name, type_name, target_name in rows
    }


def load_asset_names(
    session,
    refs: list[tuple[AssetKind, uuid.UUID]],
) -> dict[tuple[AssetKind, uuid.UUID], str]:
    """Batch-resolve visible ``(kind, id) -> display name`` values."""

    if not refs:
        return {}
    by_kind: dict[AssetKind, set[uuid.UUID]] = {}
    for kind, asset_id in refs:
        by_kind.setdefault(kind, set()).add(asset_id)
    names: dict[tuple[AssetKind, uuid.UUID], str] = {}
    for kind, ids in by_kind.items():
        if kind is AssetKind.ONTOLOGY_OPERATION:
            names.update(_load_ontology_operation_names(session, ids))
            continue
        module = get_kind(kind)
        model = module.model_loader()
        name_col = getattr(model, module.name_column, None)
        id_col = getattr(model, "id", None)
        if name_col is None or id_col is None:
            continue
        rows = session.execute(
            select(id_col, name_col).where(col(id_col).in_(list(ids)))
        ).all()
        for row_id, row_name in rows:
            if row_name is not None:
                names[(kind, row_id)] = str(row_name)
    return names
