"""Resolve relationship mapping selectors consistently for execution and scheduling."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import any_
from sqlalchemy.dialects.postgresql import array as pg_array
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, selected_branch_scope
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _ensure_same_tabular_scope,
    _tenant_filter,
    normalized_row_filter,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    ensure_target_project_in_tenant,
    foreign_target_project,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    identifier_target_namespace,
    source_record_project,
    source_record_type,
)
from backend.modules.ontology.tabular_mapping.identifiers.claim_writers import claim_writer_ids
from backend.modules.ontology.tabular_mapping.lineage import (
    current_reference_ids,
    mapping_dependency_ids,
    referenced_mapping,
    relationship_target_version,
)


def lookup_target_mapping(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rel: dict[str, Any],
) -> TabularOntologyMapping | None:
    """The mapping a relationship's targets come from.

    ``project_id`` is the relationship's own project. A relationship that names
    ``target_project_id`` finds its target mapping in that project, on its Main.
    """

    foreign = foreign_target_project(rel, project_id)
    if foreign is None:
        return _lookup_in_project(session, project_id=project_id, tenant_id=tenant_id, rel=rel)
    ensure_target_project_in_tenant(
        session,
        source_project_id=project_id,
        target_project_id=foreign,
        label="Target mapping",
    )
    with owner_main_scope(foreign, session):
        return _lookup_in_project(session, project_id=foreign, tenant_id=tenant_id, rel=rel)


def _lookup_in_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rel: dict[str, Any],
) -> TabularOntologyMapping | None:
    raw_id = rel.get("target_mapping_id")
    if raw_id:
        try:
            mapping_id = uuid.UUID(str(raw_id))
        except ValueError as exc:
            raise MappingValidationError(f"Invalid target_mapping_id {raw_id!r}") from exc
        referenced = referenced_mapping(
            session, mapping_id, project_id=project_id, tenant_id=tenant_id
        )
        if referenced is not None:
            _ensure_same_tabular_scope(
                source_project_id=project_id,
                source_tenant_id=tenant_id,
                target_project_id=referenced.project_id,
                target_tenant_id=referenced.tenant_id,
                label="Target mapping",
            )
        # The stored id may name any version: the reference follows the
        # lineage to the version that now holds those entities.
        mapping = None if referenced is None else relationship_target_version(session, referenced)
        if mapping is None:
            raise MappingValidationError(
                f"Target mapping {mapping_id} was purged or no longer exists, and no "
                "active mapping took over its entities."
            )
        expected_type = rel.get("target_entity_type")
        expected_columns = rel.get("target_identity_columns")
        config = mapping.mapping_config or {}
        if (expected_type and config.get("entity_type") != expected_type) or (
            expected_columns and config.get("identity_columns") != expected_columns
        ):
            version_note = "" if mapping.id == mapping_id else f" (now mapping {mapping.id})"
            raise MappingValidationError(
                f"Target mapping {mapping_id}{version_note} does not match the "
                "relationship's target entity type and identity columns."
            )
        return mapping
    raw_table_id = rel.get("target_datatable_id")
    if raw_table_id:
        try:
            datatable_id = uuid.UUID(str(raw_table_id))
        except ValueError as exc:
            raise MappingValidationError(f"Invalid target_datatable_id {raw_table_id!r}") from exc
        stmt = (
            select(TabularOntologyMapping)
            .where(col(TabularOntologyMapping.datatable_id) == datatable_id)
            .where(col(TabularOntologyMapping.project_id) == project_id)
            .where(branch_scope_clause(TabularOntologyMapping))
            .order_by(
                col(TabularOntologyMapping.version).desc(),
                col(TabularOntologyMapping.id).desc(),
            )
        )
        # A table can feed several entity types and identity domains. Version
        # ordering is meaningful only among compatible target mappings.
        config_column = col(TabularOntologyMapping.mapping_config)
        if rel.get("target_entity_type"):
            stmt = stmt.where(config_column["entity_type"].astext == rel["target_entity_type"])
        if rel.get("target_identity_columns"):
            stmt = stmt.where(config_column["identity_columns"] == rel["target_identity_columns"])
        stmt = _tenant_filter(stmt, TabularOntologyMapping, tenant_id)
        active = session.scalars(
            stmt.where(col(TabularOntologyMapping.status) == "active").limit(1)
        ).one_or_none()
        if active is None:
            # The table's newest mapping may have been replaced by a mapping on
            # a newer table (a model upgrade), so its targets moved there, or
            # retired, so its records stay as it left them.
            newest = session.scalars(stmt.limit(1)).one_or_none()
            return None if newest is None else relationship_target_version(session, newest)

        def completed_run_query(mapping_id: Any):
            completed_run = select(TabularOntologyMaterializationRun.id).where(
                col(TabularOntologyMaterializationRun.mapping_id) == mapping_id,
                col(TabularOntologyMaterializationRun.project_id) == project_id,
                col(TabularOntologyMaterializationRun.status) == "completed",
                branch_scope_clause(TabularOntologyMaterializationRun),
            )
            return _tenant_filter(completed_run, TabularOntologyMaterializationRun, tenant_id)

        if session.scalar(completed_run_query(active.id).limit(1)) is not None:
            return active
        active_filter = normalized_row_filter(active.mapping_config)
        for predecessor in session.scalars(
            stmt.where(
                col(TabularOntologyMapping.status) == "superseded",
                col(TabularOntologyMapping.version) < active.version,
                completed_run_query(col(TabularOntologyMapping.id)).exists(),
            )
        ):
            if normalized_row_filter(predecessor.mapping_config) == active_filter:
                return predecessor
        return active
    return None


#: Statuses of earlier mapping versions whose entities a newer version reuses.
PREDECESSOR_MAPPING_STATUSES = ("superseded", "retired", "purged")


def target_mapping_version_ids(
    session: Session, target_mapping: TabularOntologyMapping
) -> list[uuid.UUID]:
    """The target mapping plus the earlier versions whose entities it reuses.

    A new mapping version takes over the entities its predecessors produced
    for the same table, entity type, identity columns and row filter. Until
    it materializes, those entities exist only under the predecessors'
    contributions, so relationship target lookups read every version and the
    newest contribution per row wins. Sibling mappings on the same table
    (another entity type, identity or row filter) stay excluded.
    """

    # Another project's mapping is read on its owner's Main.
    with owner_main_scope(target_mapping.project_id, session):
        config = target_mapping.mapping_config or {}
        stmt = select(TabularOntologyMapping.id, TabularOntologyMapping.mapping_config).where(
            col(TabularOntologyMapping.datatable_id) == target_mapping.datatable_id,
            col(TabularOntologyMapping.project_id) == target_mapping.project_id,
            col(TabularOntologyMapping.id) != target_mapping.id,
            col(TabularOntologyMapping.status).in_(PREDECESSOR_MAPPING_STATUSES),
            col(TabularOntologyMapping.mapping_config)["entity_type"].astext
            == str(config.get("entity_type") or ""),
            branch_scope_clause(TabularOntologyMapping),
        )
        stmt = _tenant_filter(stmt, TabularOntologyMapping, target_mapping.tenant_id)
        row_filter = normalized_row_filter(config)
        return [
            target_mapping.id,
            *(
                mapping_id
                for mapping_id, predecessor_config in session.execute(stmt).all()
                if (predecessor_config or {}).get("identity_columns")
                == config.get("identity_columns")
                and normalized_row_filter(predecessor_config) == row_filter
            ),
        ]


def contribution_in_versions(target_mapping_ids: Sequence[uuid.UUID]) -> ColumnElement[bool]:
    """Contributions written by any of ``target_mapping_version_ids``.

    ``= ANY(array)`` rather than ``IN`` keeps one bound parameter and an
    index condition on the contribution mapping column.
    """

    return col(EntityTabularContribution.mapping_id) == any_(pg_array(list(target_mapping_ids)))


def resolved_mapping_dependency_ids(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    project_branch_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """Resolve inferred selectors afresh; never pin mutable target choices in config."""
    config = dict(mapping.mapping_config or {})
    # Keep explicit missing IDs in the snapshot, preserving existing invalid-
    # target validation at execution and disappearance/reappearance detection.
    dependencies = set(mapping_dependency_ids(config))
    relationships = config.get("relationship_mappings")
    if not isinstance(relationships, list):
        return sorted(dependencies - {mapping.id}, key=str)
    with selected_branch_scope(project_branch_id):
        # An explicit target id executes against its lineage's active version,
        # so that mapping's runs are what this one depends on.
        dependencies.update(
            current_reference_ids(
                session,
                list(dependencies),
                project_id=mapping.project_id,
                tenant_id=mapping.tenant_id,
            ).values()
        )
        writer_keys: set[tuple[str, str]] = set()
        for relationship in relationships:
            if not isinstance(relationship, dict) or relationship.get("target_mapping_id"):
                continue
            namespace = identifier_target_namespace(relationship)
            if namespace is not None:
                # Another project's writers are never this mapping's dependencies,
                # exactly as for a target mapping there.
                if foreign_target_project(relationship, mapping.project_id) is None:
                    writer_keys.add((str(relationship.get("target_entity_type") or ""), namespace))
                record_type = source_record_type(relationship)
                if record_type is not None and (
                    source_record_project(relationship, mapping.project_id) == mapping.project_id
                ):
                    # The claims its cells' records hold are written by this project's mappings.
                    writer_keys.add((record_type, namespace))
                continue
            target = lookup_target_mapping(
                session,
                project_id=mapping.project_id,
                tenant_id=mapping.tenant_id,
                rel=relationship,
            )
            if target is not None:
                dependencies.add(target.id)
        # Entries that share a kind and namespace share one writer lookup.
        for entity_type, namespace in writer_keys:
            dependencies.update(
                claim_writer_ids(
                    session,
                    project_id=mapping.project_id,
                    tenant_id=mapping.tenant_id,
                    entity_type=entity_type,
                    namespace=namespace,
                )
            )
    return sorted(dependencies - {mapping.id}, key=str)
