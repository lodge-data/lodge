"""Fixtures for published-app tests that need real access tuples and grants.

API tests run on one connection as the non-owner runtime role, which cannot
write grants (the policies refuse it, as in production). Governance writes here
step out to the schema owner for the statement and back, on the same connection,
so the app under test sees them in its own transaction.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.database_roles import owner_role as owner_role


@dataclass
class AthleteKeys:
    project_id: uuid.UUID
    dimension: uuid.UUID
    keys: dict[str, uuid.UUID]


def define_dimension(
    session: Session, project: Project, dimension_key: str, values: list[str]
) -> AthleteKeys:
    dimension = uuid.uuid4()
    keys = {value: uuid.uuid4() for value in values}
    with owner_role(session):
        session.execute(
            text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:id, :tenant, :project, 'scope', :key, :key)"
            ),
            {
                "id": dimension,
                "tenant": project.tenant_id,
                "project": project.id,
                "key": dimension_key,
            },
        )
        for value, key_id in keys.items():
            session.execute(
                text(
                    "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                    "VALUES (:id, :tenant, :project, :dimension, :value, :value)"
                ),
                {
                    "id": key_id,
                    "tenant": project.tenant_id,
                    "project": project.id,
                    "dimension": dimension,
                    "value": value,
                },
            )
    return AthleteKeys(project.id, dimension, keys)


def restrict_entity(
    session: Session, defined: AthleteKeys, entity_id: uuid.UUID, *values: str
) -> None:
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset(defined.keys[v] for v in values))})
    )
    with owner_role(session):
        tuple_id = intern_requirements(session, defined.project_id, requirement)
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": entity_id},
        )


def grant_guest(session: Session, defined: AthleteKeys, guest_id: uuid.UUID, *values: str) -> None:
    with owner_role(session):
        replace_principal_grants(
            session,
            defined.project_id,
            AccessPrincipal("guest", str(guest_id)),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[defined.keys[value] for value in values],
        )


def _requirement(defined: AthleteKeys, values: tuple[str, ...]) -> AccessRequirements:
    return AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset(defined.keys[v] for v in values))})
    )


def grant_principal(
    session: Session, defined: AthleteKeys, principal: AccessPrincipal, *values: str
) -> None:
    """Give any principal (user, guest, service account) direct keys."""
    with owner_role(session):
        replace_principal_grants(
            session,
            defined.project_id,
            principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[defined.keys[value] for value in values],
        )


def restrict_record(
    session: Session, defined: AthleteKeys, table: str, record_id: uuid.UUID, *values: str
) -> None:
    """Classify one row of any policed table with a read requirement."""
    if not table.replace("_", "").isalnum():
        raise ValueError(f"unexpected table name {table!r}")
    with owner_role(session):
        tuple_id = intern_requirements(session, defined.project_id, _requirement(defined, values))
        session.execute(
            text(f"UPDATE {table} SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": record_id},
        )


def restrict_operation(
    session: Session,
    defined: AthleteKeys,
    kind: str,
    target_id: uuid.UUID,
    operation: str,
    *values: str,
    property_name: str | None = None,
) -> uuid.UUID:
    """Require ``values`` for one non-read operation on a record or one of its fields.

    Reads stay open. Returns the rule id that owns the contribution.
    """
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.operation_requirements import (
        set_rule_operations,
    )

    rule_id = uuid.uuid4()
    requirement = _requirement(defined, values)
    open_record = AccessRequirements(frozenset())
    with owner_role(session):
        set_rule_operations(
            session,
            defined.project_id,
            AssetKind(kind),
            target_id,
            rule_id,
            frozenset({operation}),  # type: ignore[arg-type]
            open_record if property_name else requirement,
            {property_name: requirement} if property_name else {},
        )
    return rule_id
