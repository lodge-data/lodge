"""Set-based membership reads for normalized time-series sources."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Collection, Iterable

from sqlalchemy import func, or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import (
    is_main_owned,
    is_owned_by,
    main_owned_clause,
    owned_by_clause,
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


def datatable_backed_entity_ids(
    session: Session,
    *,
    entity_ids: Iterable[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Collection[str],
) -> set[uuid.UUID]:
    """Return IDs with matching DataTable history without creating ref DTOs."""

    entity_ids = tuple(entity_ids)
    property_names = tuple(dict.fromkeys(property_names))
    if not entity_ids or not property_names:
        return set()
    owners = source_owners(
        session, entity_ids=entity_ids, project_id=project_id, tenant_id=tenant_id
    )
    entity_ids = tuple(owners)
    branch_id = current_project_branch_id()
    source_statement = select(  # type: ignore[call-overload]
        col(EntityTimeSeriesSourceRef.entity_id),
        col(EntityTimeSeriesSourceRef.mapping_id),
        col(EntityTimeSeriesSourceRef.project_id),
        col(EntityTimeSeriesSourceRef.project_branch_id),
        col(EntityTimeSeriesSourceRef.definition_fingerprint),
    ).join(
        TabularOntologyMapping,
        col(TabularOntologyMapping.id) == col(EntityTimeSeriesSourceRef.mapping_id),
    ).where(
        col(EntityTimeSeriesSourceRef.entity_id).in_(entity_ids),
        col(EntityTimeSeriesSourceRef.project_id) == project_id,
        col(TabularOntologyMapping.status) == "active",
        or_(
            main_owned_clause(EntityTimeSeriesSourceRef),
            owned_by_clause(EntityTimeSeriesSourceRef, branch_id),
        ),
    )
    source_statement = tenant_filter(source_statement, EntityTimeSeriesSourceRef, tenant_id)
    source_rows = list(session.exec(source_statement).all())
    legacy_statement = select(
        col(EntityTimeSeriesPropertyRef.entity_id),
        col(EntityTimeSeriesPropertyRef.mapping_id),
        col(EntityTimeSeriesPropertyRef.project_id),
        col(EntityTimeSeriesPropertyRef.project_branch_id),
    ).join(
        TabularOntologyMapping,
        col(TabularOntologyMapping.id) == col(EntityTimeSeriesPropertyRef.mapping_id),
    ).where(
        col(EntityTimeSeriesPropertyRef.entity_id).in_(entity_ids),
        col(EntityTimeSeriesPropertyRef.project_id) == project_id,
        col(TabularOntologyMapping.status) == "active",
        col(EntityTimeSeriesPropertyRef.property_name).in_(property_names),
        or_(
            main_owned_clause(EntityTimeSeriesPropertyRef),
            owned_by_clause(EntityTimeSeriesPropertyRef, branch_id),
        ),
    )
    legacy_statement = tenant_filter(legacy_statement, EntityTimeSeriesPropertyRef, tenant_id)
    legacy_rows = list(session.exec(legacy_statement).all())
    coverage: dict[tuple[uuid.UUID, uuid.UUID | None], EntityTimeSeriesSourceRefCoverage] = {}
    if source_rows:
        coverage_statement = select(EntityTimeSeriesSourceRefCoverage).where(
            col(EntityTimeSeriesSourceRefCoverage.mapping_id).in_(
                tuple(row.mapping_id for row in source_rows)
            ),
            col(EntityTimeSeriesSourceRefCoverage.project_id).in_(
                tuple(row.project_id for row in source_rows)
            ),
            or_(
                main_owned_clause(EntityTimeSeriesSourceRefCoverage),
                owned_by_clause(EntityTimeSeriesSourceRefCoverage, branch_id),
            ),
            col(EntityTimeSeriesSourceRefCoverage.materialization_run_id).is_not(None),
        )
        coverage_statement = tenant_filter(
            coverage_statement, EntityTimeSeriesSourceRefCoverage, tenant_id
        )
        coverage = {
            (row.mapping_id, row.project_branch_id): row
            for row in session.exec(coverage_statement).all()
        }
    candidate_mapping_ids = {row.mapping_id for row in source_rows}
    candidate_mapping_ids.update(row.mapping_id for row in legacy_rows)
    empty_scopes = empty_snapshot_scopes(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        branch_id=branch_id,
        mapping_ids=candidate_mapping_ids,
    )
    empty_snapshot_mapping_ids = {mapping_id for mapping_id, _ in empty_scopes}
    invalid_scopes = {
        (row.mapping_id, row.project_branch_id)
        for row in source_rows
        if (
            (row.mapping_id, row.project_branch_id) not in coverage
            or row.definition_fingerprint
            != coverage[(row.mapping_id, row.project_branch_id)].definition_fingerprint
        )
    }
    valid_sources = [
        row
        for row in source_rows
        if (row.mapping_id, row.project_branch_id) not in invalid_scopes
        and (row.mapping_id, row.project_branch_id) in coverage
    ]
    definition_keys: set[tuple[uuid.UUID, uuid.UUID | None, str]] = set()
    definition_counts: defaultdict[tuple[uuid.UUID, uuid.UUID | None, str], int] = defaultdict(int)
    if valid_sources:
        definitions_statement = select(
            EntityTimeSeriesPropertyDefinition.mapping_id,
            EntityTimeSeriesPropertyDefinition.project_branch_id,
            EntityTimeSeriesPropertyDefinition.definition_fingerprint,
        ).where(
            col(EntityTimeSeriesPropertyDefinition.mapping_id).in_(
                tuple(row.mapping_id for row in valid_sources)
            ),
            col(EntityTimeSeriesPropertyDefinition.project_id).in_(
                tuple(row.project_id for row in valid_sources)
            ),
            col(EntityTimeSeriesPropertyDefinition.definition_fingerprint).in_(
                tuple(row.definition_fingerprint for row in valid_sources)
            ),
            col(EntityTimeSeriesPropertyDefinition.property_name).in_(property_names),
            or_(
                main_owned_clause(EntityTimeSeriesPropertyDefinition),
                owned_by_clause(EntityTimeSeriesPropertyDefinition, branch_id),
            ),
        )
        definitions_statement = tenant_filter(
            definitions_statement, EntityTimeSeriesPropertyDefinition, tenant_id
        )
        for row in session.exec(definitions_statement).all():
            key = (row.mapping_id, row.project_branch_id, row.definition_fingerprint)
            definition_keys.add(key)
            definition_counts[key] += 1
    expected_definition_count = len(set(property_names))
    invalid_scopes.update(
        {
            (row.mapping_id, row.project_branch_id)
            for row in valid_sources
            if definition_counts[
                (row.mapping_id, row.project_branch_id, row.definition_fingerprint)
            ]
            != expected_definition_count
        }
    )
    normalized_ids = {
        row.entity_id
        for row in valid_sources
        if (
            (row.mapping_id, row.project_branch_id, row.definition_fingerprint) in definition_keys
            and (row.mapping_id, row.project_branch_id) not in invalid_scopes
            and row.mapping_id not in empty_snapshot_mapping_ids
        )
    }

    legacy_scopes = {(row.mapping_id, row.project_branch_id) for row in legacy_rows}
    covered = _covered_scopes(
        session,
        tenant_id,
        branch_id,
        legacy_scopes.difference(invalid_scopes),
        {row.project_id for row in legacy_rows},
    )
    legacy_ids = {
        row.entity_id
        for row in legacy_rows
        if (
            (
                (row.mapping_id, row.project_branch_id) not in covered
                or (row.mapping_id, row.project_branch_id) in invalid_scopes
            )
            and row.mapping_id not in empty_snapshot_mapping_ids
        )
    }
    return {
        owner_id
        for source_id in normalized_ids | legacy_ids
        for owner_id in owners.get(source_id, ())
    }


def _covered_scopes(
    session: Session,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    scopes: set[tuple[uuid.UUID, uuid.UUID | None]],
    project_ids: set[uuid.UUID],
) -> set[tuple[uuid.UUID, uuid.UUID | None]]:
    if not scopes:
        return set()
    mapping_ids = {mapping_id for mapping_id, _branch_id in scopes}
    statement = select(EntityTimeSeriesSourceRefCoverage).where(
        col(EntityTimeSeriesSourceRefCoverage.mapping_id).in_(tuple(mapping_ids)),
        col(EntityTimeSeriesSourceRefCoverage.project_id).in_(tuple(project_ids)),
        or_(
            main_owned_clause(EntityTimeSeriesSourceRefCoverage),
            owned_by_clause(EntityTimeSeriesSourceRefCoverage, branch_id),
        ),
        col(EntityTimeSeriesSourceRefCoverage.materialization_run_id).is_not(None),
    )
    statement = tenant_filter(statement, EntityTimeSeriesSourceRefCoverage, tenant_id)
    coverage = {
        (row.mapping_id, row.project_branch_id): row
        for row in session.exec(statement).all()
        if is_main_owned(row) or is_owned_by(row, branch_id)
    }
    return {(row.mapping_id, row.project_branch_id) for row in coverage.values()}


def empty_snapshot_scopes(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    mapping_ids: set[uuid.UUID],
) -> set[tuple[uuid.UUID, uuid.UUID | None]]:
    """Find complete branch snapshots whose source set is intentionally empty."""

    if branch_id is None or not mapping_ids:
        return set()
    statement = select(EntityTimeSeriesSourceRefCoverage).where(
        col(EntityTimeSeriesSourceRefCoverage.project_id) == project_id,
        col(EntityTimeSeriesSourceRefCoverage.mapping_id).in_(tuple(mapping_ids)),
        owned_by_clause(EntityTimeSeriesSourceRefCoverage, branch_id),
        col(EntityTimeSeriesSourceRefCoverage.materialization_run_id).is_not(None),
        col(EntityTimeSeriesSourceRefCoverage.source_count) == 0,
    )
    statement = tenant_filter(statement, EntityTimeSeriesSourceRefCoverage, tenant_id)
    coverage_rows = list(session.exec(statement).all())
    definition_counts = {
        (row.mapping_id, row.definition_fingerprint): int(row.definition_count)
        for row in coverage_rows
    }
    if coverage_rows:
        definition_statement = (
            select(
                col(EntityTimeSeriesPropertyDefinition.mapping_id),
                col(EntityTimeSeriesPropertyDefinition.definition_fingerprint),
                func.count(),
            )
            .where(
                col(EntityTimeSeriesPropertyDefinition.project_id) == project_id,
                owned_by_clause(EntityTimeSeriesPropertyDefinition, branch_id),
                col(EntityTimeSeriesPropertyDefinition.mapping_id).in_(tuple(mapping_ids)),
                col(EntityTimeSeriesPropertyDefinition.definition_fingerprint).in_(
                    tuple(row.definition_fingerprint for row in coverage_rows)
                ),
            )
            .group_by(
                col(EntityTimeSeriesPropertyDefinition.mapping_id),
                col(EntityTimeSeriesPropertyDefinition.definition_fingerprint),
            )
        )
        definition_statement = tenant_filter(
            definition_statement, EntityTimeSeriesPropertyDefinition, tenant_id
        )
        definition_counts = {
            (row[0], row[1]): int(row[2]) for row in session.execute(definition_statement).all()
        }
    return {
        (row.mapping_id, row.project_branch_id)
        for row in coverage_rows
        if definition_counts.get((row.mapping_id, row.definition_fingerprint), 0)
        == row.definition_count
    }


def tenant_filter(statement, model, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return statement
    return statement.where(col(model.tenant_id) == tenant_id)


__all__ = ["datatable_backed_entity_ids", "empty_snapshot_scopes", "tenant_filter"]
