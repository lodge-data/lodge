"""Entity upsert helpers for tabular ontology materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, cast

from sqlalchemy import any_, bindparam, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session, col

from backend.core.io.postgres_copy import copy_insert_values
from backend.core.ontology.registry.property_merging import preserve_time_series_properties
from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED, Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.foreign_inbound import lift_foreign_link_tombstone
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    generated_entity_projection_column_values,
)
from backend.modules.ontology.source_writeback.holds import held_out
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _entity_output_properties,
    _tenant_filter,
    mapping_lineage_key,
    normalized_row_filter,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_rows,
    materialization_input_write,
)
from backend.modules.ontology.tabular_mapping.materialization.property_merge_sql import (
    without_transaction_marker,
)
from backend.modules.ontology.tabular_mapping.replacement import (
    project_mappings_where,
    replaced_chain,
)

_INSERT_CHUNK_SIZE = 5000
_PROJECTION_UPDATE_CHUNK_SIZE = 5000
_COMMON_PROJECTION_COLUMNS = frozenset(
    {
        "projection_run_id",
        "source_asset_kind",
        "source_asset_id",
        "source_materialization_id",
        "source_locator",
        "projector_id",
        "write_scope",
        "confidence",
        "review_status",
        "project_branch_id",
    }
)
_ENTITY_COLUMN_NAMES = tuple(column.name for column in cast(Any, Entity).__table__.columns)


def upsert_tabular_entity(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    prior: ExistingContribution | None,
    existing_entities_by_id: ExistingEntityCache,
    canonical_name: str,
    properties: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    projection_column_values: dict[str, Any] | None = None,
    resolved_entity_id: uuid.UUID | None = None,
) -> tuple[Entity, bool]:
    # The generated projection columns depend only on the envelope (run
    # constant) and the property-name set (constant per mapping on clean
    # rows); the caller caches them so a million-row loop does not rebuild
    # the same locator dict twice per row.
    if projection_column_values is None:
        projection_column_values = generated_entity_projection_column_values(
            projection_envelope,
            properties=_entity_output_properties(
                properties, derived=validation.time_series_property_names
            ),
        )
    entity_created = False
    if prior is not None and prior.entity_id is not None:
        entity = existing_entities_by_id.get_or_load(prior.entity_id)
        if entity is None:
            entity = new_tabular_entity(
                mapping=mapping,
                datatable=datatable,
                validation=validation,
                canonical_name=canonical_name,
                properties=properties,
                projection_envelope=projection_envelope,
                projection_column_values=projection_column_values,
            )
            entity_created = True
        elif entity.source_mapping_id == mapping.id or existing_entities_by_id.taken_over(
            entity.source_mapping_id,
            lambda owner: _takes_over(session, owner, mapping),
        ):
            _refresh_tabular_entity(
                entity,
                mapping=mapping,
                datatable=datatable,
                validation=validation,
                canonical_name=canonical_name,
                properties=properties,
                projection_envelope=projection_envelope,
                projection_column_values=projection_column_values,
            )
            if entity.archived_at is not None and not existing_entities_by_id.resolution_merged(
                entity.id
            ):
                entity.archived_at = None
                lift_foreign_link_tombstone(session, entity.id)
        else:
            contribute_attached_properties(
                entity,
                properties=properties,
                reserved=existing_entities_by_id.owner_property_names(entity.source_mapping_id),
            )
            if (
                entity.archived_at is not None
                and entity.archived_reason == ARCHIVE_REASON_SOURCE_REMOVED
                and not existing_entities_by_id.resolution_merged(entity.id)
            ):
                # Its owner stopped listing the record; this row lists it again.
                entity.archived_at = None
                entity.archived_reason = None
                lift_foreign_link_tombstone(session, entity.id)
    elif resolved_entity_id is not None:
        entity = existing_entities_by_id.get_or_load(resolved_entity_id)
        if entity is None:
            raise RuntimeError("The identifier target entity is no longer available.")
        contribute_attached_properties(
            entity,
            properties=properties,
            reserved=existing_entities_by_id.owner_property_names(entity.source_mapping_id),
        )
    else:
        entity = new_tabular_entity(
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            canonical_name=canonical_name,
            properties=properties,
            projection_envelope=projection_envelope,
            projection_column_values=projection_column_values,
        )
        entity_created = True
    return entity, entity_created


def contribute_attached_properties(
    entity: Entity,
    *,
    properties: dict[str, Any],
    reserved: frozenset[str],
) -> None:
    """Write a row's facts onto an entity another mapping owns.

    A mapping whose rows attach to an existing record (an identifier claim
    resolving to it, or a record a different mapping created) adds the
    properties the owning mapping does not declare. The owner's own keys, its
    name and its ``_tabular`` source metadata stay the owner's. Later runs
    overwrite the attached values, and cleanup removes them once no surviving
    contribution declares them (``purge_unsupported_entity_properties``).

    A blank cell clears a value the record holds, but never adds an empty
    key: the record had no such field, and a null records no fact to trace.
    A null an earlier run left behind is dropped the same way.
    """

    contributed = {
        key: value for key, value in properties.items() if key != "_tabular" and key not in reserved
    }
    if not contributed:
        return
    current = entity.properties or {}
    blank = {
        key for key, value in contributed.items() if value is None and current.get(key) is None
    }
    merged = {
        key: value
        for key, value in {**current, **held_out(current, contributed)}.items()
        if key not in blank
    }
    # The attached time-series shadows join the owner's temporal
    # classification, so consumers still read them as temporal.
    candidate = preserve_time_series_properties(merged, (current, properties))
    if candidate != current:
        entity.properties = candidate


def _takes_over(
    session: Session,
    owner: TabularOntologyMapping | None,
    mapping: TabularOntologyMapping,
) -> bool:
    """Whether the records ``owner`` made are now this mapping's to refresh.

    Approving a mapping replaces an active or retired predecessor for the same
    table, entity type and row filter, under a new id. Its entities are this mapping's to
    refresh; without this a new version (a newly mapped column, say) left every
    existing entity untouched and only reached rows it created. A mapping on
    another table takes over only the chain it declares through
    ``replaces_mapping_id``. Entities owned by any other mapping, such as the
    canonical owner a derived mapping attaches to, are still left alone.

    One mapping may also replace several that split the table by row filter. An
    inactive owner that no active version succeeds under its own filter will never
    refresh its records again, so the mapping that now lists their rows does.
    """
    if owner is None or owner.status not in {"superseded", "retired"}:
        return False
    if owner.datatable_id != mapping.datatable_id:
        return owner.id in replaced_chain(session, mapping).mapping_ids
    owner_config = owner.mapping_config or {}
    config = mapping.mapping_config or {}
    return (
        owner.tenant_id == mapping.tenant_id
        and str(owner_config.get("entity_type") or "").strip()
        == str(config.get("entity_type") or "").strip()
        and (
            normalized_row_filter(owner_config) == normalized_row_filter(config)
            or not _has_active_version(session, owner)
        )
    )


def _has_active_version(session: Session, owner: TabularOntologyMapping) -> bool:
    """Whether an active mapping on ``owner``'s table continues its lineage."""
    lineage = mapping_lineage_key(owner.mapping_config)
    return any(
        mapping_lineage_key(candidate.mapping_config) == lineage
        for candidate in project_mappings_where(
            session,
            project_id=owner.project_id,
            tenant_id=owner.tenant_id,
            criteria=[
                col(TabularOntologyMapping.datatable_id) == owner.datatable_id,
                col(TabularOntologyMapping.status) == "active",
            ],
        )
    )


def _refresh_tabular_entity(
    entity: Entity,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    canonical_name: str,
    properties: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    projection_column_values: dict[str, Any],
) -> None:
    current_aliases = entity.aliases or []
    aliases = (
        current_aliases if canonical_name in current_aliases else [*current_aliases, canonical_name]
    )
    current_properties = entity.properties or {}
    candidate_properties = preserve_time_series_properties(
        {**current_properties, **held_out(current_properties, properties)},
        (current_properties,),
    )
    # Same rule as the set-based path (PROPERTIES_UNCHANGED_PREDICATE): an
    # entity whose properties differ only in the ingest transaction marker is
    # unchanged and keeps the marker of the run that last changed it.
    # Writing the fresh marker made every re-sync of identical rows a change.
    merged_properties = (
        current_properties
        if without_transaction_marker(candidate_properties)
        == without_transaction_marker(current_properties)
        else candidate_properties
    )
    desired_values = {
        "aliases": aliases,
        "properties": merged_properties,
        "context_summary": entity.context_summary or _context_summary(datatable),
        "entity_type": validation.entity_type,
        "canonical_name": canonical_name,
        "source_mapping_id": mapping.id,
        "source_identity_key": _source_identity_key(properties),
        **projection_column_values,
    }
    for key, value in desired_values.items():
        if key in _COMMON_PROJECTION_COLUMNS:
            continue
        if getattr(entity, key) != value:
            setattr(entity, key, value)


def bulk_update_tabular_entity_projection_columns(
    session: Session,
    *,
    entity_ids: set[uuid.UUID],
    projection_envelope: ProjectionEnvelope,
) -> None:
    """Refresh common projection audit columns without per-entity ORM updates."""

    if not entity_ids:
        return
    generated_values = generated_entity_projection_column_values(
        projection_envelope,
        properties=(),
    )
    values = {
        key: value for key, value in generated_values.items() if key in _COMMON_PROJECTION_COLUMNS
    }
    values["updated_at"] = utcnow()
    ids = list(entity_ids)
    with session.no_autoflush:
        if session.get_bind().dialect.name == "postgresql":
            entity_ids_param = bindparam(
                "entity_ids",
                type_=ARRAY(PG_UUID(as_uuid=True)),
            )
            stmt = (
                update(Entity)
                .where(
                    col(Entity.id) == any_(entity_ids_param),
                    col(Entity.project_id) == projection_envelope.project_id,
                )
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            stmt = _tenant_filter(stmt, Entity, projection_envelope.tenant_id)
            with materialization_input_write(session, "entity", ids):
                session.execute(stmt, {"entity_ids": ids})
            return
        for start in range(0, len(ids), _PROJECTION_UPDATE_CHUNK_SIZE):
            stmt = (
                update(Entity)
                .where(
                    col(Entity.id).in_(ids[start : start + _PROJECTION_UPDATE_CHUNK_SIZE]),
                    col(Entity.project_id) == projection_envelope.project_id,
                )
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            stmt = _tenant_filter(stmt, Entity, projection_envelope.tenant_id)
            with materialization_input_write(
                session, "entity", ids[start : start + _PROJECTION_UPDATE_CHUNK_SIZE]
            ):
                session.execute(stmt)


def persist_new_tabular_entities(
    session: Session,
    *,
    entities: list[Entity],
    values: list[dict[str, Any]] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> int:
    entity_values = (
        values if values is not None else [tabular_entity_value(entity) for entity in entities]
    )
    if not entity_values:
        return 0
    table = cast(Any, Entity).__table__
    persisted = 0
    total = len(entity_values)
    for offset in range(0, total, _INSERT_CHUNK_SIZE):
        chunk = entity_values[offset : offset + _INSERT_CHUNK_SIZE]
        with materialization_input_rows(session, "entity", chunk):
            copy_insert_values(session, table=table, values=chunk)
        persisted += len(chunk)
        if progress_callback is not None:
            progress_callback(persisted, total)
    if entity_values[0]["project_branch_id"] is not None:
        from backend.modules.project_branches.created_changes import (
            record_created_branch_changes,
        )

        # Batched, not one upsert round trip per entity: a 475k-entity run
        # issued 475k single-row INSERT..ON CONFLICT statements here, which
        # both dominated "Saving entities" wall time on branches and churned
        # project_branch_changes into the bloat that made every branch count
        # a 13-second scan.
        record_created_branch_changes(
            session,
            project_id=entity_values[0]["project_id"],
            tenant_id=entity_values[0]["tenant_id"],
            rows=[
                {
                    "resource_kind": "entity",
                    "resource_id": value["id"],
                    "display_name": value["canonical_name"],
                    "details": {
                        "entity_type": value["entity_type"],
                        "source_asset_kind": value["source_asset_kind"],
                        "source_asset_id": value["source_asset_id"],
                    },
                }
                for value in entity_values
            ],
        )
    return len(entity_values)


def tabular_entity_value(entity: Entity) -> dict[str, Any]:
    # Compiled rows are model_construct instances, whose complete SQLAlchemy
    # column payload already lives in ``__dict__``. Copying those values by
    # descriptor lookup for every row is measurable at production cardinality.
    state = getattr(entity, "__dict__", {})
    if all(name in state for name in _ENTITY_COLUMN_NAMES):
        return {name: state[name] for name in _ENTITY_COLUMN_NAMES}
    return {name: getattr(entity, name) for name in _ENTITY_COLUMN_NAMES}


def new_tabular_entity(
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    canonical_name: str,
    properties: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    projection_column_values: dict[str, Any],
    entity_id: uuid.UUID | None = None,
) -> Entity:
    return Entity.model_construct(
        **new_tabular_entity_values(
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            canonical_name=canonical_name,
            properties=properties,
            projection_envelope=projection_envelope,
            projection_column_values=projection_column_values,
            entity_id=entity_id,
        )
    )


def new_tabular_entity_values(
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    canonical_name: str,
    properties: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    projection_column_values: dict[str, Any],
    entity_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Build validated COPY values without allocating an Entity model."""
    now = utcnow()
    values = {
        "id": entity_id or uuid.uuid4(),
        "created_at": now,
        "updated_at": now,
        "project_id": mapping.project_id,
        "project_branch_id": projection_envelope.project_branch_id,
        "tenant_id": projection_envelope.tenant_id,
        "archived_at": None,
        "valid_from": None,
        "valid_to": None,
        "entity_type": validation.entity_type,
        "canonical_name": canonical_name,
        "aliases": [canonical_name],
        "properties": properties,
        "mention_count": 1,
        "source_documents": [],
        "context_summary": _context_summary(datatable),
        "source_mapping_id": mapping.id,
        "source_identity_key": _source_identity_key(properties),
        "projection_run_id": None,
        "source_asset_kind": None,
        "source_asset_id": None,
        "source_materialization_id": None,
        "source_locator": None,
        "output_locator": None,
        "projector_id": None,
        "write_scope": None,
        "confidence": None,
        "review_status": "accepted",
        **projection_column_values,
    }
    return values


def _context_summary(datatable: DataTable) -> str:
    return f"Materialized from DataTable {datatable.display_name}"[:500]


def _source_identity_key(properties: dict[str, Any]) -> str | None:
    tabular = properties.get("_tabular")
    if not isinstance(tabular, dict):
        return None
    row_key = str(tabular.get("row_key") or "").strip()
    return row_key or None
