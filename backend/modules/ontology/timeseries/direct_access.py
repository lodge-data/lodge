"""Apply source-record permissions before remapping direct observations."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping

from sqlalchemy import select, text
from sqlmodel import Session, col

from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.modules.permissions.data_access.rules import AccessOperation


def source_entities(session: Session, ids: Collection[uuid.UUID]) -> list[Entity]:
    """Load governed history sources, including originals shadowed by a branch copy.

    The supplied IDs come from the branch-scoped history lookup. Bypassing the
    ORM overlay here does not bypass database row-level security.
    """
    if not ids:
        return []
    statement = (
        select(Entity)
        .where(col(Entity.id).in_(ids))
        .execution_options(include_all_project_branches=True)
    )
    return list(session.execute(statement).scalars())


def admitted_direct_fields(
    session: Session,
    *,
    source_ids: Collection[uuid.UUID],
    property_names: Collection[str],
    operation: AccessOperation,
    scope: tuple[uuid.UUID, uuid.UUID | None] | None = None,
) -> dict[uuid.UUID, set[str]]:
    if get_access_principal() is None:
        return {source: set(property_names) for source in source_ids}
    if not source_ids:
        return {}
    assert_governed(session)
    from backend.modules.ontology.timeseries.visibility import visible_timeseries_property_names

    ids = list(set(source_ids))
    allowed: dict[uuid.UUID, set[str]] = {}
    for start in range(0, len(ids), 5000):
        chunk = ids[start : start + 5000]
        requirements: dict[uuid.UUID, set[uuid.UUID]] = {source: {source} for source in chunk}
        branch_id = current_project_branch_id()
        if branch_id is not None:
            for original, copy, change_type in session.execute(
                text("""SELECT logical_resource_id, resource_id, change_type
                        FROM project_branch_changes
                        WHERE branch_id = :branch AND resource_kind = 'entity'
                          AND logical_resource_id = ANY(CAST(:ids AS uuid[]))"""),
                {"branch": branch_id, "ids": chunk},
            ):
                if change_type == "deleted":
                    requirements[original].clear()
                else:
                    requirements[original].add(copy)
        entities = source_entities(
            session, {item for values in requirements.values() for item in values}
        )
        if scope is not None:
            entities = [
                entity for entity in entities
                if (entity.project_id, entity.tenant_id) == scope
            ]
        visible = visible_timeseries_property_names(
            session, entities=entities, property_names=property_names, operation=operation
        )
        for source, required in requirements.items():
            allowed[source] = (
                set.intersection(*(visible.get(item, set()) for item in required))
                if required else set()
            )
    return allowed


def admitted_direct_owners(
    session: Session,
    *,
    owners: Mapping[uuid.UUID, set[uuid.UUID]],
    property_name: str,
    operation: AccessOperation = "read",
) -> dict[uuid.UUID, set[uuid.UUID]]:
    allowed = admitted_direct_fields(
        session, source_ids=owners.keys(), property_names={property_name}, operation=operation
    )
    return {
        source: targets
        for source, targets in owners.items()
        if property_name in allowed.get(source, set())
    }


def assert_direct_current(
    session: Session, pairs: set[tuple[uuid.UUID, str]], operation: AccessOperation
) -> None:
    if not pairs:
        return
    allowed = admitted_direct_fields(
        session,
        source_ids={source for source, _ in pairs},
        property_names={name for _, name in pairs},
        operation=operation,
    )
    if any(name not in allowed.get(source, set()) for source, name in pairs):
        from backend.modules.ontology.timeseries.summary_projection_wait import warming_error

        raise warming_error()
