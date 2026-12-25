"""Filter lineage nodes that belong to another project branch."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import not_main_owned_clause
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.assets import AssetKind

_BRANCH_SCOPED_KINDS: tuple[tuple[AssetKind, Any], ...] = (
    (AssetKind.ENTITY, Entity),
    (AssetKind.ONTOLOGY_OPERATION, OntologyOperationRun),
    (AssetKind.FILE, FileAsset),
)


def branch_scoped_refs_to_exclude(
    session: Session,
    refs: Iterable[tuple[AssetKind, uuid.UUID]],
) -> set[tuple[AssetKind, uuid.UUID]]:
    """Return refs outside Main or the selected branch overlay."""

    branch_id = current_project_branch_id()
    ids_by_kind: dict[AssetKind, set[uuid.UUID]] = defaultdict(set)
    for kind, asset_id in refs:
        ids_by_kind[kind].add(asset_id)

    excluded: set[tuple[AssetKind, uuid.UUID]] = set()
    for kind, model in _BRANCH_SCOPED_KINDS:
        ids = ids_by_kind.get(kind)
        if not ids:
            continue
        predicate: sa.ColumnElement[bool] = not_main_owned_clause(model)
        if branch_id is not None:
            predicate = sa.and_(predicate, col(model.project_branch_id) != branch_id)
        rows = session.scalars(
            select(model.id)
            .where(col(model.id).in_(ids), predicate)
            .execution_options(include_all_project_branches=True)
        ).all()
        excluded.update((kind, row_id) for row_id in rows)
    return excluded


__all__ = ["branch_scoped_refs_to_exclude"]
