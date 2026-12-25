"""Name, cardinality, and entity-type-reference validation for relationship
type definitions.

``from_entity_type`` / ``to_entity_type`` must resolve to an existing
:class:`EntityTypeDefinition` in the same project — or be the wildcard
``"*"``. Validated at the service layer; not FK-enforced (the Entity model
itself uses string ``entity_type``, so ontology references stay strings).
"""

from __future__ import annotations

import re
import uuid
from typing import Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITIES,
    ENTITY_TYPE_WILDCARD,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types import InvalidPropertyError

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def validate_qualifier_discriminators(values: list[str], properties: list[dict]) -> list[str]:
    names = {prop["name"] for prop in properties}
    if len(values) > 32 or len(set(values)) != len(values):
        raise InvalidPropertyError("Qualifier discriminators must contain at most 32 unique names")
    if any(value not in names for value in values):
        raise InvalidPropertyError(
            "Qualifier discriminators must name declared relationship properties"
        )
    return list(values)


class UnknownEntityTypeError(ValueError):
    """Raised when ``from_entity_type`` / ``to_entity_type``
    references a name that doesn't exist in the project's entity
    type registry and isn't the wildcard."""


class UnknownCardinalityError(ValueError):
    """Raised when ``cardinality`` isn't in :data:`CARDINALITIES`."""


def _validate_name(name: str) -> None:
    if not _NAME_RE.match(name):
        raise InvalidPropertyError(
            f"name {name!r} must match {_NAME_RE.pattern} "
            "(lowercase letters, digits, underscores; first char a letter)"
        )


def _validate_cardinality(cardinality: str) -> None:
    if cardinality not in CARDINALITIES:
        raise UnknownCardinalityError(
            f"cardinality {cardinality!r} must be one of {sorted(CARDINALITIES)!r}"
        )


def _validate_entity_type_reference(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    type_name: str,
    field_label: str,
    foreign: bool = False,
) -> None:
    """Confirm a from/to reference resolves to an entity type
    definition of ``project_id``, or is the wildcard.

    ``field_label`` ("from_entity_type" / "to_entity_type") is
    used in the error message so a caller can tell which side
    of the relationship is wrong without re-introspecting.
    ``foreign`` says ``project_id`` is the project that owns a
    side naming another project, which the message names.
    """

    if type_name == ENTITY_TYPE_WILDCARD:
        return
    if project_id is None:
        raise ValueError("project_id is required for ontology relationship types")
    stmt = select(EntityTypeDefinition.id).where(col(EntityTypeDefinition.name) == type_name)
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    # A type of another project is read on that project's Main (rule 3).
    with owner_main_scope(project_id, session):
        stmt = stmt.where(branch_scope_clause(EntityTypeDefinition))
        found = session.scalar(stmt)
    if found is None:
        raise UnknownEntityTypeError(
            f"{field_label} {type_name!r} does not exist in "
            + (
                f"this project's entity type registry (use {ENTITY_TYPE_WILDCARD!r} for any type)"
                if not foreign
                else "the entity type registry of the project that owns it"
            )
        )


def validate_type_side(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    foreign_project_id: Optional[uuid.UUID],
    type_name: str,
    field_label: str,
) -> None:
    """Confirm one side of a relationship type.

    A side without ``foreign_project_id`` names a type of this project, or the
    wildcard. A side that names another project must be in this project's
    tenant and name one entity type that exists there.
    """

    if foreign_project_id is None:
        _validate_entity_type_reference(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            type_name=type_name,
            field_label=field_label,
        )
        return
    if foreign_project_id == project_id:
        raise UnknownEntityTypeError(
            f"{field_label} project is this project; leave it empty for a type of this project"
        )
    if type_name == ENTITY_TYPE_WILDCARD:
        raise UnknownEntityTypeError(
            f"{field_label} names another project, so it must name one entity type of that project"
        )
    owner = session.get(Project, foreign_project_id)
    if owner is None or owner.tenant_id != tenant_id:
        raise UnknownEntityTypeError(
            f"{field_label} project does not exist in this project's organization"
        )
    _validate_entity_type_reference(
        session,
        tenant_id=tenant_id,
        project_id=foreign_project_id,
        type_name=type_name,
        field_label=field_label,
        foreign=True,
    )
