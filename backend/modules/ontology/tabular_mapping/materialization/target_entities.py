"""Load relationship target entities by row key for tabular materialization."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import literal_column, or_, text
from sqlalchemy.sql.expression import ColumnClause
from sqlmodel import Session, col, select

from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import (
    _EntityEndpointRef,
    _json_safe,
    _tenant_filter,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _chunked_strings,
    _chunked_uuids,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_target_preload import (
    ESTIMATED_RETAINED_BYTES_PER_KEY,
    bounded_relationship_target_row_keys,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    contribution_in_versions,
    target_mapping_version_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.target_query import (
    relationship_target_endpoint_query,
    target_access_params,
    target_query_params,
)


def _mapping_entity_type(mapping: TabularOntologyMapping) -> str:
    return str((mapping.mapping_config or {}).get("entity_type") or "")


def _bounded_target_identity_index(
    session: Session,
    *,
    target_mapping: TabularOntologyMapping,
    target_entities_by_row_key: dict[str, _EntityEndpointRef],
    target_identity_columns: list[str],
    tenant_id: uuid.UUID | None,
    target_mapping_ids: Sequence[uuid.UUID],
) -> dict[tuple[Any, ...], _EntityEndpointRef]:
    """Index a bounded dimension by raw identity values once per mapping.

    The target mapping may belong to another project; it is read on that
    project's Main.
    """

    if not target_entities_by_row_key:
        return {}
    with owner_main_scope(target_mapping.project_id, session):
        identities_by_row_key: dict[str, dict[str, Any]] = {}
        for row_key_chunk in _chunked_strings(set(target_entities_by_row_key), 5000):
            stmt = (
                select(
                    EntityTabularContribution.row_key,
                    EntityTabularContribution.identity_values,
                )
                .where(
                    col(EntityTabularContribution.datatable_id) == target_mapping.datatable_id,
                    contribution_in_versions(target_mapping_ids),
                    col(EntityTabularContribution.row_key).in_(row_key_chunk),
                    col(EntityTabularContribution.relationship_id).is_(None),
                )
                .order_by(col(EntityTabularContribution.updated_at).desc())
            )
            stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
            for row_key, identity_values in session.execute(stmt).all():
                if row_key is not None and isinstance(identity_values, dict):
                    identities_by_row_key.setdefault(row_key, identity_values)
        return {
            tuple(_json_safe(identity.get(column)) for column in target_identity_columns): endpoint
            for row_key, endpoint in target_entities_by_row_key.items()
            if (identity := identities_by_row_key.get(row_key)) is not None
        }


def _load_bounded_relationship_target_entities(
    session: Session,
    *,
    target_mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    byte_budget: int,
    target_mapping_ids: Sequence[uuid.UUID],
    readable_tuple_ids: frozenset[uuid.UUID] | None = None,
) -> dict[str, _EntityEndpointRef] | None:
    """Load a small reference mapping without scanning the source table.

    Direct relationships commonly point at bounded dimensions such as teams,
    venues, and conferences. Reading those target keys once is cheaper than
    decoding every wide source row just to discover the same few hundred keys.
    The byte budget preserves the prior source-filtered path for large targets.
    A target of another project is read on that project's Main, restricted to
    ``readable_tuple_ids`` (see ``relationship_target_endpoint_query``).
    """

    with owner_main_scope(target_mapping.project_id, session):
        target_row_keys = bounded_relationship_target_row_keys(
            session,
            target_mapping=target_mapping,
            target_mapping_ids=target_mapping_ids,
            target_entity_type=_mapping_entity_type(target_mapping),
            tenant_id=tenant_id,
            byte_budget=byte_budget,
        )
        if target_row_keys is None:
            return None
        return _load_relationship_target_entities(
            session,
            target_mapping=target_mapping,
            target_row_keys=target_row_keys,
            tenant_id=tenant_id,
            project_id=project_id,
            target_mapping_ids=target_mapping_ids,
            readable_tuple_ids=readable_tuple_ids,
        )


def _estimated_target_cache_bytes(targets: dict[str, _EntityEndpointRef]) -> int:
    """Conservative retained size used by the run-wide direct-target budget."""

    import sys

    return sum(sys.getsizeof(row_key) + ESTIMATED_RETAINED_BYTES_PER_KEY for row_key in targets)


def _load_relationship_target_entities(
    session: Session,
    *,
    target_mapping: TabularOntologyMapping,
    target_row_keys: set[str],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    target_mapping_ids: Sequence[uuid.UUID] | None = None,
    readable_tuple_ids: frozenset[uuid.UUID] | None = None,
) -> dict[str, _EntityEndpointRef]:
    """Resolve target row keys across the target mapping's version lineage.

    ``target_mapping_ids`` defaults to ``target_mapping_version_ids``; callers
    that already computed it pass it to skip the lookup. ``readable_tuple_ids``
    restricts a target of another project to entities the run may read.
    """

    if not target_row_keys:
        return {}
    if target_mapping_ids is None:
        target_mapping_ids = target_mapping_version_ids(session, target_mapping)
    if session.get_bind().dialect.name == "postgresql":
        return _load_relationship_target_entities_with_key_table(
            session,
            target_mapping=target_mapping,
            target_row_keys=target_row_keys,
            tenant_id=tenant_id,
            project_id=project_id,
            target_mapping_ids=target_mapping_ids,
            readable_tuple_ids=readable_tuple_ids,
        )

    entity_ids_by_row_key: dict[str, uuid.UUID] = {}
    for row_key_chunk in _chunked_strings(target_row_keys, 5000):
        stmt = (
            select(EntityTabularContribution.row_key, EntityTabularContribution.entity_id)
            .join(Entity, col(Entity.id) == col(EntityTabularContribution.entity_id))
            .where(col(EntityTabularContribution.datatable_id) == target_mapping.datatable_id)
            .where(contribution_in_versions(target_mapping_ids))
            .where(col(EntityTabularContribution.project_id) == project_id)
            .where(col(EntityTabularContribution.relationship_id).is_(None))
            .where(col(Entity.entity_type) == _mapping_entity_type(target_mapping))
            .where(col(EntityTabularContribution.row_key).in_(row_key_chunk))
            .order_by(col(EntityTabularContribution.updated_at).desc())
        )
        stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
        for row_key, entity_id in session.execute(stmt).all():
            if row_key is not None and entity_id is not None:
                entity_ids_by_row_key.setdefault(row_key, entity_id)

    entity_ids = set(entity_ids_by_row_key.values())
    if not entity_ids:
        return {}

    entities_by_id = _load_entity_endpoint_refs_by_id(
        session,
        entity_ids=entity_ids,
        tenant_id=tenant_id,
        project_id=project_id,
        readable_tuple_ids=readable_tuple_ids,
    )

    return {
        row_key: entity
        for row_key, entity_id in entity_ids_by_row_key.items()
        if (entity := entities_by_id.get(entity_id)) is not None
    }


def _load_relationship_target_entities_with_key_table(
    session: Session,
    *,
    target_mapping: TabularOntologyMapping,
    target_row_keys: set[str],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    target_mapping_ids: Sequence[uuid.UUID],
    readable_tuple_ids: frozenset[uuid.UUID] | None = None,
) -> dict[str, _EntityEndpointRef]:
    table_name = f"tmp_tabular_target_row_keys_{uuid.uuid4().hex}"
    session.execute(
        text(
            f"""
            CREATE TEMPORARY TABLE {table_name} (
                row_key TEXT PRIMARY KEY
            ) ON COMMIT DROP
            """
        )
    )
    copy_insert_text_rows(
        session,
        table_name=table_name,
        column_names=["row_key"],
        rows=[(row_key,) for row_key in target_row_keys],
    )
    return {
        row_key: _EntityEndpointRef(
            id=entity_id,
            project_id=row_project_id,
            tenant_id=row_tenant_id,
        )
        for row_key, entity_id, row_project_id, row_tenant_id in session.execute(
            relationship_target_endpoint_query(
                tenant_id=tenant_id,
                temporary_key_table=table_name,
                readable_tuple_ids=readable_tuple_ids,
            ),
            {
                "datatable_id": target_mapping.datatable_id,
                "mapping_ids": [str(mapping_id) for mapping_id in target_mapping_ids],
                "project_id": project_id,
                "entity_type": _mapping_entity_type(target_mapping),
                "tenant_id": tenant_id,
                **target_query_params(session, project_id=project_id),
                **target_access_params(readable_tuple_ids),
            },
        ).all()
        if row_key is not None and entity_id is not None
    }


def readable_entities_only(stmt: Any, readable_tuple_ids: frozenset[uuid.UUID] | None) -> Any:
    """Narrow an ``entities`` select to rows the run may read; ``None`` reads every row."""

    if readable_tuple_ids is None:
        return stmt
    access_tuple: ColumnClause[Any] = literal_column("entities.access_tuple_id")
    return stmt.where(or_(access_tuple.is_(None), access_tuple.in_(readable_tuple_ids)))


def _load_entity_endpoint_refs_by_id(
    session: Session,
    *,
    entity_ids: set[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    readable_tuple_ids: frozenset[uuid.UUID] | None = None,
) -> dict[uuid.UUID, _EntityEndpointRef]:
    if not entity_ids:
        return {}
    entities_by_id: dict[uuid.UUID, _EntityEndpointRef] = {}
    for entity_id_chunk in _chunked_uuids(entity_ids, 5000):
        stmt = (
            select(Entity.id, Entity.project_id, Entity.tenant_id)
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.id).in_(entity_id_chunk))
        )
        stmt = readable_entities_only(_tenant_filter(stmt, Entity, tenant_id), readable_tuple_ids)
        for entity_id, row_project_id, row_tenant_id in session.execute(stmt).all():
            entities_by_id[entity_id] = _EntityEndpointRef(
                id=entity_id,
                project_id=row_project_id,
                tenant_id=row_tenant_id,
            )
    return entities_by_id


def _load_entities_by_id(
    session: Session,
    *,
    entity_ids: set[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[uuid.UUID, Entity]:
    if not entity_ids:
        return {}
    entities_by_id: dict[uuid.UUID, Entity] = {}
    for entity_id_chunk in _chunked_uuids(entity_ids, 5000):
        stmt = (
            select(Entity)
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.id).in_(entity_id_chunk))
        )
        stmt = _tenant_filter(stmt, Entity, tenant_id)
        for entity in session.scalars(stmt).all():
            entities_by_id[entity.id] = entity
    return entities_by_id


__all__ = [
    "_bounded_target_identity_index",
    "_estimated_target_cache_bytes",
    "_load_bounded_relationship_target_entities",
    "_load_entities_by_id",
    "_load_entity_endpoint_refs_by_id",
    "_load_relationship_target_entities",
    "_mapping_entity_type",
]
