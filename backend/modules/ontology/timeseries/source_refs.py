"""Read normalized source buckets with a legacy property-ref fallback."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, Collection, Iterable, Mapping

from sqlalchemy import and_, exists, or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import (
    is_main_owned,
    is_owned_by,
    main_owned_clause,
    owned_by_clause,
    owner_of,
    same_owner_clause,
)
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from backend.modules.ontology.timeseries.source_ref_membership import (
    datatable_backed_entity_ids,
)
from backend.modules.ontology.timeseries.source_ref_membership import (
    empty_snapshot_scopes as _empty_snapshot_scopes,
)
from backend.modules.ontology.timeseries.source_ref_membership import (
    tenant_filter as _tenant_filter,
)


def list_entity_timeseries_refs(
    session: Session,
    *,
    entity_ids: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Collection[str] | None = None,
    owners: Mapping[uuid.UUID, set[uuid.UUID]] | None = None,
) -> dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]]:
    """Return property-shaped views without multiplying persisted source rows.

    Normalized rows are expanded only for the requested entities.  A complete
    coverage marker suppresses legacy rows for that mapping/branch, which is
    essential during a partial or failed rematerialization: readers never mix
    old and new outputs for one mapping.

    ``owners`` is ``source_owners`` for exactly these entities, project and
    tenant, when the caller already resolved it for another source lookup.
    """

    if not entity_ids:
        return {}
    if property_names is not None and not property_names:
        return {entity_id: [] for entity_id in entity_ids}
    if owners is None:
        owners = source_owners(
            session, entity_ids=entity_ids, project_id=project_id, tenant_id=tenant_id
        )
    entity_ids = list(owners)
    branch_id = current_project_branch_id()
    normalized, invalid_scopes, normalized_mapping_ids = _normalized_refs(
        session,
        entity_ids,
        project_id,
        tenant_id,
        branch_id,
        property_names=property_names,
    )
    legacy, legacy_mapping_ids = _legacy_candidates(
        session,
        entity_ids,
        project_id,
        tenant_id,
        branch_id,
        property_names=property_names,
        invalid_scopes=invalid_scopes,
    )
    empty_snapshot_scopes = _empty_snapshot_scopes(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        branch_id=branch_id,
        mapping_ids=normalized_mapping_ids | legacy_mapping_ids,
    )
    refs = _shadow_main_refs([*normalized, *legacy], branch_id, empty_snapshot_scopes, session)
    by_entity: dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]] = defaultdict(list)
    for ref in refs:
        for owner_id in owners.get(ref.entity_id, ()):
            by_entity[owner_id].append(ref)
    for values in by_entity.values():
        values.sort(key=lambda item: (item.property_name, str(item.id)))
    return dict(by_entity)


def _normalized_refs(
    session: Session,
    entity_ids: Iterable[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    *,
    property_names: Collection[str] | None,
) -> tuple[
    list[EntityTimeSeriesPropertyRef],
    set[tuple[uuid.UUID, uuid.UUID | None]],
    set[uuid.UUID],
]:
    def _scope(row: Any) -> tuple[uuid.UUID, uuid.UUID | None]:
        # Keyed by owner: a merged branch's publication is Main's under
        # either label, and compaction relabels its tables one at a time.
        return (row.mapping_id, owner_of(row, session))

    statement = (
        select(EntityTimeSeriesSourceRef)
        .join(
            TabularOntologyMapping,
            col(TabularOntologyMapping.id) == col(EntityTimeSeriesSourceRef.mapping_id),
        )
        .where(
            col(EntityTimeSeriesSourceRef.entity_id).in_(tuple(entity_ids)),
            col(EntityTimeSeriesSourceRef.project_id) == project_id,
            col(TabularOntologyMapping.status) == "active",
            or_(
                main_owned_clause(EntityTimeSeriesSourceRef),
                owned_by_clause(EntityTimeSeriesSourceRef, branch_id),
            ),
        )
    )
    statement = _tenant_filter(statement, EntityTimeSeriesSourceRef, tenant_id)
    sources = list(session.exec(statement).all())
    if not sources:
        return [], set(), set()
    mapping_ids = {source.mapping_id for source in sources}
    coverage_statement = select(EntityTimeSeriesSourceRefCoverage).where(
        col(EntityTimeSeriesSourceRefCoverage.mapping_id).in_(tuple(mapping_ids)),
        col(EntityTimeSeriesSourceRefCoverage.project_id).in_(
            tuple(source.project_id for source in sources)
        ),
        or_(
            main_owned_clause(EntityTimeSeriesSourceRefCoverage),
            owned_by_clause(EntityTimeSeriesSourceRefCoverage, branch_id),
        ),
        col(EntityTimeSeriesSourceRefCoverage.materialization_run_id).is_not(None),
    )
    coverage_statement = _tenant_filter(
        coverage_statement, EntityTimeSeriesSourceRefCoverage, tenant_id
    )
    coverage = {
        _scope(row): row
        for row in session.exec(coverage_statement).all()
    }
    invalid_scopes = {
        _scope(source)
        for source in sources
        if (
            _scope(source) not in coverage
            or source.definition_fingerprint != coverage[_scope(source)].definition_fingerprint
        )
    }
    if invalid_scopes:
        # A published marker is a whole-scope fence.  If any requested source
        # belongs to a different fingerprint, discard the scope's normalized
        # rows and let the legacy path serve the last coherent publication.
        sources = [source for source in sources if _scope(source) not in invalid_scopes]
    sources = [
        source
        for source in sources
        if _scope(source) in coverage
        and (is_main_owned(source, session) or is_owned_by(source, branch_id))
    ]
    if not sources:
        return [], invalid_scopes, mapping_ids
    fingerprints = {source.definition_fingerprint for source in sources}
    definitions_statement = select(EntityTimeSeriesPropertyDefinition).where(
        col(EntityTimeSeriesPropertyDefinition.mapping_id).in_(tuple(mapping_ids)),
        col(EntityTimeSeriesPropertyDefinition.project_id).in_(
            tuple(source.project_id for source in sources)
        ),
        col(EntityTimeSeriesPropertyDefinition.definition_fingerprint).in_(tuple(fingerprints)),
        or_(
            main_owned_clause(EntityTimeSeriesPropertyDefinition),
            owned_by_clause(EntityTimeSeriesPropertyDefinition, branch_id),
        ),
    )
    definitions_statement = _tenant_filter(
        definitions_statement, EntityTimeSeriesPropertyDefinition, tenant_id
    )
    definitions = defaultdict(list)
    for definition in session.exec(definitions_statement).all():
        definitions[(*_scope(definition), definition.definition_fingerprint)].append(definition)
    definition_invalid_scopes = {
        _scope(source)
        for source in sources
        if len(definitions[(*_scope(source), source.definition_fingerprint)])
        != coverage[_scope(source)].definition_count
    }
    if definition_invalid_scopes:
        invalid_scopes.update(definition_invalid_scopes)
        sources = [source for source in sources if _scope(source) not in definition_invalid_scopes]
    # Validate the complete publication above before projecting requested fields.
    # Select once per definition set, not once for every source entity.
    if property_names is not None:
        wanted = frozenset(property_names)
        for key, values in definitions.items():
            definitions[key] = [value for value in values if value.property_name in wanted]
    refs: list[EntityTimeSeriesPropertyRef] = []
    for source in sources:
        for definition in definitions[(*_scope(source), source.definition_fingerprint)]:
            refs.append(
                source_property_view(
                    source,
                    definition,
                    coverage[_scope(source)].materialization_run_id,
                )
            )
    return refs, invalid_scopes, mapping_ids


def _legacy_candidates(
    session: Session,
    entity_ids: Iterable[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    *,
    property_names: Collection[str] | None,
    invalid_scopes: set[tuple[uuid.UUID, uuid.UUID | None]],
) -> tuple[list[EntityTimeSeriesPropertyRef], set[uuid.UUID]]:
    statement = (
        select(EntityTimeSeriesPropertyRef)
        .join(
            TabularOntologyMapping,
            col(TabularOntologyMapping.id) == col(EntityTimeSeriesPropertyRef.mapping_id),
        )
        .where(
            col(EntityTimeSeriesPropertyRef.entity_id).in_(tuple(entity_ids)),
            col(EntityTimeSeriesPropertyRef.project_id) == project_id,
            col(TabularOntologyMapping.status) == "active",
            or_(
                main_owned_clause(EntityTimeSeriesPropertyRef),
                owned_by_clause(EntityTimeSeriesPropertyRef, branch_id),
            ),
        )
    )
    statement = _tenant_filter(statement, EntityTimeSeriesPropertyRef, tenant_id)
    if property_names:
        statement = statement.where(
            col(EntityTimeSeriesPropertyRef.property_name).in_(tuple(property_names))
        )
    coverage_exists = exists(
        select(1)
        .select_from(EntityTimeSeriesSourceRefCoverage)
        .where(
            col(EntityTimeSeriesSourceRefCoverage.mapping_id)
            == col(EntityTimeSeriesPropertyRef.mapping_id),
            col(EntityTimeSeriesSourceRefCoverage.project_id)
            == col(EntityTimeSeriesPropertyRef.project_id),
            same_owner_clause(EntityTimeSeriesSourceRefCoverage, EntityTimeSeriesPropertyRef),
            col(EntityTimeSeriesSourceRefCoverage.tenant_id).is_not_distinct_from(
                col(EntityTimeSeriesPropertyRef.tenant_id)
            ),
            col(EntityTimeSeriesSourceRefCoverage.materialization_run_id).is_not(None),
        )
        .correlate(EntityTimeSeriesPropertyRef)
    )
    if invalid_scopes:
        invalid_scope = or_(
            *(
                and_(
                    col(EntityTimeSeriesPropertyRef.mapping_id) == mapping_id,
                    owned_by_clause(EntityTimeSeriesPropertyRef, scope_branch),
                )
                for mapping_id, scope_branch in invalid_scopes
            )
        )
        statement = statement.where(or_(invalid_scope, ~coverage_exists))
    else:
        statement = statement.where(~coverage_exists)
    legacy_rows = list(session.exec(statement).all())
    # Covered legacy rows cannot contribute to this read. Their normalized
    # counterparts already supply the mapping scope, so a preliminary scan of
    # every candidate legacy ref only repeats the expensive entity lookup.
    return legacy_rows, {row.mapping_id for row in legacy_rows}


def _shadow_main_refs(
    refs: list[EntityTimeSeriesPropertyRef],
    branch_id: uuid.UUID | None,
    empty_snapshot_scopes: set[tuple[uuid.UUID, uuid.UUID | None]] | None = None,
    session: Session | None = None,
) -> list[EntityTimeSeriesPropertyRef]:
    if branch_id is None:
        return [ref for ref in refs if is_main_owned(ref, session)]
    shadowed = {
        (
            ref.entity_id,
            ref.mapping_id,
            ref.datatable_id,
            ref.property_name,
            ref.identity_filter_key or "",
        )
        for ref in refs
        if is_owned_by(ref, branch_id)
    }
    empty_snapshot_scopes = empty_snapshot_scopes or set()
    return [
        ref
        for ref in refs
        if is_owned_by(ref, branch_id)
        or (
            is_main_owned(ref, session)
            and (ref.mapping_id, branch_id) not in empty_snapshot_scopes
            and (
                ref.entity_id,
                ref.mapping_id,
                ref.datatable_id,
                ref.property_name,
                ref.identity_filter_key or "",
            )
            not in shadowed
        )
    ]


__all__ = ["datatable_backed_entity_ids", "list_entity_timeseries_refs"]


def source_property_view(source, definition, materialization_run_id):
    """Stable property-shaped view of a normalized source bucket."""
    # These values come from persisted, typed source/definition rows. This is
    # a transient read view, not a new ORM row to attach or persist.
    return EntityTimeSeriesPropertyRef.model_construct(
        id=uuid.uuid5(
            uuid.NAMESPACE_URL, f"lodge:timeseries:{source.id}:{definition.property_name}"
        ),
        created_at=source.created_at,
        updated_at=source.updated_at,
        tenant_id=source.tenant_id,
        project_id=source.project_id,
        project_branch_id=source.project_branch_id,
        entity_id=source.entity_id,
        mapping_id=source.mapping_id,
        materialization_run_id=materialization_run_id,
        datatable_id=source.datatable_id,
        property_name=definition.property_name,
        timestamp_column=definition.timestamp_column,
        value_column=definition.value_column,
        value_type=definition.value_type,
        identity_filter_key=source.identity_filter_key,
        identity_filter=dict(source.identity_filter or {}),
    )
