"""Semantic validation of a refinement proposal against the live schema.

Where :mod:`proposal` checks item *shape*, this module checks the proposal
is *self-consistent against the project's current types*: every referenced
type exists, demotion targets are real, and the resulting subtype DAG has
valid strata with no cycles -- the exact invariants
``entity_types.service`` enforces per-type, generalized to a whole batch.

Validation runs on both sides of the review: the refiner runs it to flag a
malformed AI proposal, and ``apply`` runs it again on the operator's edited
submission so an edited-in cycle or a dangling parent is rejected (422)
rather than written.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from sqlalchemy import ColumnElement
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.schema_refiner.proposal import (
    DISPOSITION_DEMOTE,
    DISPOSITION_WORLD,
    STRATUM_DISPOSITIONS,
    EntityTypeProposal,
    RefinementProposal,
)

# Same snake_case contract entity_types.service enforces for property names,
# so a demoted role's attribute name is a valid property on its target type.
_ATTRIBUTE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class InvalidProposalError(ValueError):
    """Raised when a proposal is not self-consistent with the live schema.

    The message names the precise offending item so the API surfaces an
    actionable 422 and the refiner surfaces an actionable fallback reason.
    """


def _tenant_clause(model: Any, project: Project) -> ColumnElement[bool]:
    if project.tenant_id is None:
        return col(model.tenant_id).is_(None)
    return col(model.tenant_id) == project.tenant_id


def entity_types_by_name(
    session: Session, project: Project, *, include_deprecated: bool = False
) -> dict[str, EntityTypeDefinition]:
    """All of the project's entity types keyed by name (tenant-scoped)."""
    stmt = (
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.project_id) == project.id)
        .where(_tenant_clause(EntityTypeDefinition, project))
    )
    if not include_deprecated:
        stmt = stmt.where(col(EntityTypeDefinition.deprecated_at).is_(None))
    return {row.name: row for row in session.scalars(stmt)}


def relationship_types_by_name(
    session: Session, project: Project, *, include_deprecated: bool = False
) -> dict[str, RelationshipTypeDefinition]:
    """All of the project's relationship types keyed by name (tenant-scoped)."""
    stmt = (
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .where(_tenant_clause(RelationshipTypeDefinition, project))
    )
    if not include_deprecated:
        stmt = stmt.where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    return {row.name: row for row in session.scalars(stmt)}


def _demoted_names(proposal: RefinementProposal) -> set[str]:
    return {
        item.name
        for item in proposal.entity_types
        if item.disposition == DISPOSITION_DEMOTE
    }


def _end_state_stratum(
    name: str,
    *,
    proposal_stratum: dict[str, str],
    existing: dict[str, EntityTypeDefinition],
) -> Optional[str]:
    """Stratum a type will have after apply: proposal wins, else current."""
    if name in proposal_stratum:
        return proposal_stratum[name]
    row = existing.get(name)
    return row.stratum if row is not None else None


def _end_state_parent(
    name: str,
    *,
    proposal_parent: dict[str, Optional[str]],
    existing: dict[str, EntityTypeDefinition],
) -> Optional[str]:
    """Parent a type will have after apply: proposal wins, else current."""
    if name in proposal_parent:
        return proposal_parent[name]
    row = existing.get(name)
    return row.parent_type if row is not None else None


def _validate_world_parent(
    item: EntityTypeProposal,
    *,
    existing: dict[str, EntityTypeDefinition],
    demoted: set[str],
    proposal_stratum: dict[str, str],
    proposal_parent: dict[str, Optional[str]],
) -> None:
    parent = item.parent_type
    if parent is None:
        return
    if parent == item.name:
        raise InvalidProposalError(
            f"entity type {item.name!r}: parent_type cannot be its own name"
        )
    if parent not in existing:
        raise InvalidProposalError(
            f"entity type {item.name!r}: parent_type {parent!r} is not an "
            "existing, non-deprecated type in this project"
        )
    if parent in demoted:
        raise InvalidProposalError(
            f"entity type {item.name!r}: parent_type {parent!r} is being "
            "demoted to an attribute and cannot be a subtype parent"
        )
    parent_stratum = _end_state_stratum(
        parent, proposal_stratum=proposal_stratum, existing=existing
    )
    if parent_stratum != DISPOSITION_WORLD:
        raise InvalidProposalError(
            f"entity type {item.name!r}: parent_type {parent!r} would be in "
            f"stratum {parent_stratum!r}; a world subtype's parent must be world"
        )
    # Walk the end-state parent chain from this node; a revisit is a cycle.
    seen: set[str] = {item.name}
    current: Optional[str] = parent
    while current is not None:
        if current in seen:
            raise InvalidProposalError(
                f"entity type {item.name!r}: parent_type {parent!r} would "
                f"create a cycle in the subtype hierarchy (revisits {current!r})"
            )
        seen.add(current)
        current = _end_state_parent(
            current, proposal_parent=proposal_parent, existing=existing
        )


def _validate_demotion(
    item: EntityTypeProposal,
    *,
    existing: dict[str, EntityTypeDefinition],
    demoted: set[str],
) -> None:
    if not item.attribute_on:
        raise InvalidProposalError(
            f"entity type {item.name!r}: demote_to_attribute requires "
            "'attribute_on'"
        )
    if not item.attribute_name or not _ATTRIBUTE_NAME_RE.match(item.attribute_name):
        raise InvalidProposalError(
            f"entity type {item.name!r}: attribute_name "
            f"{item.attribute_name!r} must match {_ATTRIBUTE_NAME_RE.pattern}"
        )
    if item.attribute_on not in existing:
        raise InvalidProposalError(
            f"entity type {item.name!r}: attribute_on {item.attribute_on!r} is "
            "not an existing, non-deprecated type in this project"
        )
    if item.attribute_on == item.name:
        raise InvalidProposalError(
            f"entity type {item.name!r}: cannot be demoted onto itself"
        )
    if item.attribute_on in demoted:
        raise InvalidProposalError(
            f"entity type {item.name!r}: attribute_on {item.attribute_on!r} is "
            "itself being demoted"
        )


def validate_proposal(
    session: Session, project: Project, proposal: RefinementProposal
) -> None:
    """Raise :class:`InvalidProposalError` unless the proposal is consistent.

    Consistency means: no duplicate items, every referenced type exists,
    parent / attribute targets are live (non-deprecated) and not themselves
    demoted, and the resulting world subtype DAG has valid strata with no
    cycles. An already-demoted source type is tolerated so re-applying the
    same approved proposal stays idempotent rather than erroring on the now
    deprecated row.
    """
    existing_all = entity_types_by_name(session, project, include_deprecated=True)
    active = {
        name: row for name, row in existing_all.items() if row.deprecated_at is None
    }
    demoted = _demoted_names(proposal)

    # Precompute the proposal's contribution to the end-state graph.
    proposal_stratum: dict[str, str] = {}
    proposal_parent: dict[str, Optional[str]] = {}
    seen_names: set[str] = set()
    for item in proposal.entity_types:
        if item.name in seen_names:
            raise InvalidProposalError(
                f"entity type {item.name!r} appears more than once in the proposal"
            )
        seen_names.add(item.name)
        if item.name not in existing_all:
            raise InvalidProposalError(
                f"entity type {item.name!r} is not an existing type in this project"
            )
        if item.disposition in STRATUM_DISPOSITIONS:
            proposal_stratum[item.name] = item.disposition
            proposal_parent[item.name] = (
                item.parent_type if item.disposition == DISPOSITION_WORLD else None
            )

    for item in proposal.entity_types:
        if item.disposition == DISPOSITION_DEMOTE:
            _validate_demotion(item, existing=active, demoted=demoted)
        elif item.disposition == DISPOSITION_WORLD:
            _validate_world_parent(
                item,
                existing=active,
                demoted=demoted,
                proposal_stratum=proposal_stratum,
                proposal_parent=proposal_parent,
            )

    _validate_consolidations(
        proposal,
        relationships_all=relationship_types_by_name(
            session, project, include_deprecated=True
        ),
        relationships_active=relationship_types_by_name(session, project),
    )


def _validate_consolidations(
    proposal: RefinementProposal,
    *,
    relationships_all: dict[str, RelationshipTypeDefinition],
    relationships_active: dict[str, RelationshipTypeDefinition],
) -> None:
    deprecated_names: set[str] = set()
    for item in proposal.relationship_consolidations:
        if item.deprecate in deprecated_names:
            raise InvalidProposalError(
                f"relationship {item.deprecate!r} is deprecated more than once"
            )
        deprecated_names.add(item.deprecate)
        if item.deprecate == item.into:
            raise InvalidProposalError(
                f"relationship consolidation {item.deprecate!r} cannot fold into "
                "itself"
            )
        # ``deprecate`` may already be deprecated (idempotent re-apply), so it
        # only has to exist; the survivor must be live to receive an alias.
        if item.deprecate not in relationships_all:
            raise InvalidProposalError(
                f"relationship {item.deprecate!r} is not an existing "
                "relationship type in this project"
            )
        if item.into not in relationships_active:
            raise InvalidProposalError(
                f"relationship survivor {item.into!r} is not an existing, "
                "non-deprecated relationship type in this project"
            )
    for item in proposal.relationship_consolidations:
        if item.as_alias and item.into in deprecated_names:
            raise InvalidProposalError(
                f"relationship {item.deprecate!r} cannot alias into "
                f"{item.into!r}, which is itself being deprecated"
            )


__all__ = [
    "InvalidProposalError",
    "entity_types_by_name",
    "relationship_types_by_name",
    "validate_proposal",
]
