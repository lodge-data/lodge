"""Mapping references name a lineage, not one version.

A relationship stores ``target_mapping_id`` as the id of whichever mapping
version its author picked. Approving a new version supersedes that row, and
retiring a mapping and approving a fresh one on the same table leaves it
retired; either way the entities live on under the newer version, which reuses
them by identity. A reference therefore resolves to the active mapping that
now holds the referenced version's identity contract:

- the referenced version itself while it is active;
- else the mapping that declares it replaces it (``replaces_mapping_id``,
  followed through chains and re-approvals on the replacement's own table);
- else the newest version on the same table with the same entity type and row
  filter (the key approval keeps at most one active mapping for), or the
  mapping that replaced that version on another table.

Dependents never need re-pointing when a target is replaced, and two mappings
that reference each other both stay valid whichever is re-approved first. A
reference stops resolving only when its lineage has no active mapping left.

A relationship target asks ``relationship_target_version`` instead: retiring
a lineage stops its materialization but keeps its records, so relationships
still link to them as the retired versions left them. Only a purged lineage,
whose records are gone, leaves a relationship with nothing to link to.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, col

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import mapping_lineage_key
from backend.modules.ontology.tabular_mapping.replacement import (
    INACTIVE_MAPPING_STATUSES,
    active_mappings_where,
    active_replacement,
    declared_replacements,
    project_mappings_where,
)
from backend.modules.ontology.tabular_mapping.target_run_history import latest_started_target_run


def mapping_dependency_ids(mapping_config: dict[str, Any]) -> list[uuid.UUID]:
    """The mapping ids a config's relationships store, as written, in order."""
    dependencies: list[uuid.UUID] = []
    raw_relationships = mapping_config.get("relationship_mappings")
    if not isinstance(raw_relationships, list):
        return dependencies
    for relationship in raw_relationships:
        if not isinstance(relationship, dict):
            continue
        raw_id = relationship.get("target_mapping_id")
        if not raw_id:
            continue
        try:
            dependency = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            continue
        if dependency not in dependencies:
            dependencies.append(dependency)
    return dependencies


def _lineage_versions_on_table(
    session: Session, mapping: TabularOntologyMapping
) -> list[TabularOntologyMapping]:
    """Every version on ``mapping``'s table under its lineage key, newest first.

    An active row sorts ahead of another row of the same version, which a
    branch working copy of a Main version can produce.
    """
    key = mapping_lineage_key(mapping.mapping_config)
    candidates = [
        candidate
        for candidate in project_mappings_where(
            session,
            project_id=mapping.project_id,
            tenant_id=mapping.tenant_id,
            criteria=[
                col(TabularOntologyMapping.datatable_id) == mapping.datatable_id,
                col(TabularOntologyMapping.mapping_config)["entity_type"].astext == key[0],
            ],
        )
        if mapping_lineage_key(candidate.mapping_config) == key
    ]
    return sorted(
        candidates,
        key=lambda candidate: (candidate.version, candidate.status == "active"),
        reverse=True,
    )


def _newest_version_on_table(
    session: Session, mapping: TabularOntologyMapping
) -> TabularOntologyMapping | None:
    """The newest version on ``mapping``'s table under its lineage key.

    Approval supersedes every older version under that key, so the newest
    one is the only version that can still be active.
    """
    versions = _lineage_versions_on_table(session, mapping)
    return versions[0] if versions else None


def _last_started_run_completed(session: Session, mapping: TabularOntologyMapping) -> bool:
    """Whether ``mapping``'s most recently started run completed.

    The relationship target snapshot is pinned from that run, and a target
    whose latest started run did not complete is refused at materialization.
    """
    latest = latest_started_target_run(session, mapping)
    return latest is not None and latest.status == "completed"


def current_lineage_version(
    session: Session, mapping: TabularOntologyMapping
) -> TabularOntologyMapping | None:
    """The active mapping carrying ``mapping``'s lineage, or None when none is left."""
    if mapping.status == "active":
        return mapping
    if (replacement := active_replacement(session, mapping)) is not None:
        return replacement
    newest = _newest_version_on_table(session, mapping)
    if newest is None or newest.id == mapping.id:
        return None
    if newest.status == "active":
        return newest
    # The table's lineage moved on to another table from a later version.
    return active_replacement(session, newest)


def relationship_target_version(
    session: Session, mapping: TabularOntologyMapping
) -> TabularOntologyMapping | None:
    """The version whose entities a relationship to ``mapping``'s lineage links to.

    The lineage's active version while it has one. A lineage whose newest
    version is retired keeps the entities its versions wrote (retirement stops
    materialization only; a purge removes outputs), so the relationship links
    to those records through the newest retired version whose last started
    run completed: that run's source snapshot pins the target's identity
    types, and the target lookup also reads its predecessors' rows. A version
    retired before a run of its own completed (one cancelled mid-flight) is
    passed over while an older one qualifies. A purged lineage has no
    records: None.
    """
    current = current_lineage_version(session, mapping)
    if current is not None:
        return current
    versions = _lineage_versions_on_table(session, mapping) or [mapping]
    if versions[0].status != "retired":
        return None
    retired = [version for version in versions if version.status == "retired"]
    return next(
        (version for version in retired if _last_started_run_completed(session, version)),
        retired[0],
    )


def referenced_mapping(
    session: Session,
    mapping_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyMapping | None:
    """The row a stored reference names, as the current branch sees it.

    On a branch a Main mapping the branch changed is read through its working
    copy. A row that no longer exists is stood in for by the one mapping that
    declares it replaces it, so a reference survives a merge purging the
    replaced table.
    """
    found = visible_scoped_row_or_none(session, TabularOntologyMapping, mapping_id)
    if found is not None:
        return found
    successors = declared_replacements(
        session,
        mapping_id,
        project_id=project_id,
        tenant_id=tenant_id,
        statuses=frozenset({"active", *INACTIVE_MAPPING_STATUSES}),
    )
    return successors[0] if len(successors) == 1 else None


def resolve_mapping_reference(
    session: Session,
    mapping_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyMapping | None:
    """The active mapping a stored ``target_mapping_id`` resolves to.

    A reference to a mapping outside the caller's project and tenant resolves
    to nothing; the lineage walk then only reads rows in the caller's scope.
    """
    found = referenced_mapping(session, mapping_id, project_id=project_id, tenant_id=tenant_id)
    if found is None or found.project_id != project_id or found.tenant_id != tenant_id:
        return None
    return current_lineage_version(session, found)


def resolve_relationship_target(
    session: Session,
    mapping_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyMapping | None:
    """The version a relationship's stored ``target_mapping_id`` links through.

    Like ``resolve_mapping_reference``, but a retired lineage still answers
    with its newest retired version (see ``relationship_target_version``).
    """
    found = referenced_mapping(session, mapping_id, project_id=project_id, tenant_id=tenant_id)
    if found is None or found.project_id != project_id or found.tenant_id != tenant_id:
        return None
    return relationship_target_version(session, found)


def current_reference_ids(
    session: Session,
    mapping_ids: Iterable[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, uuid.UUID]:
    """Each resolvable stored reference id mapped to its lineage's active mapping id.

    Ids of active mappings, the common case, resolve to themselves in one
    query; only the others walk their lineage.
    """
    pending = list(dict.fromkeys(mapping_ids))
    if not pending:
        return {}
    resolved = {
        mapping.id: mapping.id
        for mapping in active_mappings_where(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            criteria=[col(TabularOntologyMapping.id).in_(pending)],
        )
    }
    for mapping_id in pending:
        if mapping_id in resolved:
            continue
        current = resolve_mapping_reference(
            session, mapping_id, project_id=project_id, tenant_id=tenant_id
        )
        if current is not None:
            resolved[mapping_id] = current.id
    return resolved


def mappings_by_reference(
    session: Session,
    mappings: list[TabularOntologyMapping],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, TabularOntologyMapping]:
    """``mappings`` by id, plus every older id their references store that resolves to one."""
    by_id = {mapping.id: mapping for mapping in mappings}
    stored = {
        reference
        for mapping in mappings
        for reference in mapping_dependency_ids(mapping.mapping_config or {})
        if reference not in by_id
    }
    for reference, current_id in current_reference_ids(
        session, stored, project_id=project_id, tenant_id=tenant_id
    ).items():
        if current_id in by_id:
            by_id[reference] = by_id[current_id]
    return by_id


__all__ = [
    "current_lineage_version",
    "relationship_target_version",
    "mapping_dependency_ids",
    "current_reference_ids",
    "mappings_by_reference",
    "referenced_mapping",
    "resolve_mapping_reference",
    "resolve_relationship_target",
]
