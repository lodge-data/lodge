"""Relationship endpoints that belong to another project of the same tenant.

A relationship belongs to the project that writes it. Its endpoints may belong
to other projects of the same tenant (rule 4 of the shared ontology), and
nothing here writes another project's rows (rule 5): the edge is the writing
project's, and the foreign entity is only read.

Four checks decide a foreign endpoint:

* the entity is readable by the writer. Row-level security answers that in the
  database (``lodge_project_read`` on ``entities``), so an entity the writer
  cannot read looks exactly like a missing one;
* the writer holds ``ontology.data.read`` on the owning project
  (:func:`require_endpoint_reader`), the capability the manual create route
  checks. Reading a project is not enough to link into its ontology;
* the owning project is in the writer's tenant (:func:`require_same_tenant`);
* the writing project's relationship type declares that project for that side
  (:func:`require_declared_sides`), so the types stay the contract between the
  two projects and a link cannot reach a project nobody named.

The entity is read on its owner's Main (:func:`foreign_main_entity`), whatever
branch the writer has selected (rule 3).
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.projection.contract import ProjectionContractError


def foreign_main_entity(
    session: Session, entity_id: uuid.UUID, owner_project_id: uuid.UUID
) -> Entity | None:
    """The entity as ``owner_project_id``'s Main holds it, or ``None``."""

    with owner_main_scope(owner_project_id, session):
        return session.exec(
            select(Entity)
            .where(col(Entity.id) == entity_id, col(Entity.project_id) == owner_project_id)
            .execution_options(populate_existing=True)
        ).first()


def require_endpoint_reader(session: Session, owner_project_id: uuid.UUID, *, role: str) -> None:
    """Refuse a foreign endpoint unless the acting person may read the owner's ontology.

    A system worker (no principal) runs a saved mapping; the run checks its own
    foreign targets against the people it acts for
    (``tabular_mapping.materialization.foreign_target_access``). Any other
    principal must be a person holding ``ontology.data.read`` on the owning
    project, through the credential they act with when one is known, so an API
    key or agent run limited to some projects cannot reach past that list. The
    refusal reads like a missing entity, so it does not confirm that the entity
    exists.
    """

    from fastapi import HTTPException

    from backend.core.auth.acting_credential import acting_credential
    from backend.core.auth.asset_capability import verify_project_capability
    from backend.core.middleware.principal_context import get_access_principal
    from backend.models.access.users import User

    principal = get_access_principal()
    if principal is None:
        return
    refused = ProjectionContractError(
        f"relationship {role} entity does not belong to ontology write project_id"
    )
    if principal.kind != "user":
        raise refused
    # The credential keeps its project list; without one, the user row, not a bare
    # id, so a deployment administrator resolves as one.
    user = acting_credential(principal) or session.get(User, uuid.UUID(principal.principal_id))
    if user is None:
        raise refused
    try:
        verify_project_capability(session, owner_project_id, user, "ontology.data.read")
    except HTTPException as exc:
        raise refused from exc


def projects_share_tenant(
    session: Session, home_project_id: uuid.UUID, other_project_id: uuid.UUID
) -> bool:
    """Whether both projects exist and belong to one tenant (rule 8).

    A project without a tenant shares it with no other project.
    """

    home = session.get(Project, home_project_id)
    other = session.get(Project, other_project_id)
    return (
        home is not None
        and other is not None
        and home.tenant_id is not None
        and home.tenant_id == other.tenant_id
    )


def require_same_tenant(
    session: Session, home_project_id: uuid.UUID, owner_project_id: uuid.UUID, *, role: str
) -> None:
    """Refuse a link whose two projects are not in one tenant (rule 8)."""

    if not projects_share_tenant(session, home_project_id, owner_project_id):
        raise ProjectionContractError(
            f"relationship {role} entity belongs to a project outside this project's tenant"
        )


def relationship_type_definition(
    session: Session, project_id: uuid.UUID, relationship_type: str
) -> RelationshipTypeDefinition | None:
    """The project's definition of a relationship type in the selected branch, deprecated or not."""

    from backend.modules.project_branches.copy_on_write import branch_kind_scope_clause

    return session.exec(
        select(RelationshipTypeDefinition).where(
            col(RelationshipTypeDefinition.project_id) == project_id,
            col(RelationshipTypeDefinition.name) == relationship_type,
            branch_kind_scope_clause(RelationshipTypeDefinition, resource_kind="relationship_type"),
        )
    ).first()


def declared_foreign_projects(
    session: Session, project_id: uuid.UUID, relationship_type: str
) -> tuple[uuid.UUID | None, uuid.UUID | None] | None:
    """The projects a relationship type declares for its two sides, or ``None`` if undefined.

    ``(None, None)`` is a type that links only within its own project.
    """

    row = relationship_type_definition(session, project_id, relationship_type)
    if row is None:
        return None
    return row.from_type_project_id, row.to_type_project_id


def require_declared_sides(
    session: Session,
    project_id: uuid.UUID,
    relationship_type: str,
    *,
    from_project_id: uuid.UUID,
    to_project_id: uuid.UUID,
) -> None:
    """Refuse a cross-project edge whose type does not declare the endpoint's project."""

    declared = declared_foreign_projects(session, project_id, relationship_type)
    if declared is None:
        if from_project_id == project_id and to_project_id == project_id:
            return
        raise ProjectionContractError(
            f"relationship type {relationship_type!r} is not defined in this project, "
            "so it cannot link to another project"
        )
    for role, endpoint_project, declared_project in (
        ("source", from_project_id, declared[0]),
        ("target", to_project_id, declared[1]),
    ):
        if endpoint_project != (declared_project or project_id):
            raise ProjectionContractError(
                f"relationship type {relationship_type!r} does not declare the project of "
                f"the {role} entity as that side's entity type project"
            )


__all__ = [
    "declared_foreign_projects",
    "foreign_main_entity",
    "projects_share_tenant",
    "require_endpoint_reader",
    "require_declared_sides",
    "require_same_tenant",
]
