"""Resolve source identifiers to the visible entities that answer to them.

A record outside the ontology names an entity by a source identifier (a team
id, a CRM account id). Identity resolution may since have merged the entity
that carried that identifier into a survivor, and the survivor keeps only one
value per identifier property. The claim ledger keeps every identifier the
merged members carried, and the revision membership graph says where each
member went, so the two together answer "which entity is 103361 today".

This module owns the claim lookup and the merge walk. Whether a caller may see
the answer is decided by ``entity_visibility`` in the same call, so a hidden
survivor is indistinguishable from an identifier nobody claimed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal, Sequence

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.identity_resolution_constants import IDENTIFIER_CLAIM_INVALID
from backend.models.project_branch_changes import ProjectBranchChange
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.identity_resolution.types_constants import (
    InvalidIdentityNamespaceError,
)
from backend.modules.ontology.identity_resolution.types_identifiers import (
    normalize_identifier_value,
)
from backend.modules.permissions.data_access.rules import AccessOperation

MAX_RESOLVE_VALUES = 1_000
# One value can legitimately name several entities; this bounds the claim rows
# a single request may read so a pathological namespace cannot turn it into a
# table scan. Exceeding it is an explicit error, never a truncated answer.
MAX_CLAIM_ROWS = 20_000
MatchKind = Literal["direct", "merged_member"]


class TooManyClaimsError(Exception):
    """The requested values match more claim rows than one request may read."""


@dataclass(frozen=True)
class IdentifierCandidate:
    """One visible entity that answers to a value, and how."""

    entity_id: uuid.UUID
    matched_via: MatchKind
    # Entities merged into ``entity_id`` that carry the value. Empty when the
    # only evidence is a claim on the entity itself.
    merged_member_ids: tuple[uuid.UUID, ...]


def normalize_values(namespace_name: str, values: Sequence[str]) -> list[str | None]:
    """Each submitted value in its stored form, or None if the namespace rejects it."""

    out: list[str | None] = []
    for value in values:
        try:
            out.append(normalize_identifier_value(namespace_name, value))
        except InvalidIdentityNamespaceError:
            out.append(None)
    return out


def _claimed_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    namespace_name: str,
    normalized_values: Sequence[str],
) -> dict[str, set[uuid.UUID]]:
    """Entities with a live claim on each value, one indexed lookup.

    The select is branch-scoped by the session's ambient filter (a claim
    written on a branch is invisible from Main and from sibling branches),
    and the lookup is bounded by the tenant-leading
    ``ix_entity_identifier_claims_project_namespace_value``.
    """

    claim = EntityIdentifierClaim
    tenant_clause = (
        col(claim.tenant_id).is_(None) if tenant_id is None else col(claim.tenant_id) == tenant_id
    )
    rows = session.exec(
        select(claim.normalized_value, claim.entity_id)
        .where(
            tenant_clause,
            col(claim.project_id) == project_id,
            col(claim.namespace_name) == namespace_name,
            col(claim.normalized_value).in_(list(normalized_values)),
            col(claim.revoked_at).is_(None),
            col(claim.entity_id).is_not(None),
            col(claim.validation_status) != IDENTIFIER_CLAIM_INVALID,
        )
        .distinct()
        .limit(MAX_CLAIM_ROWS + 1)
    ).all()
    if len(rows) > MAX_CLAIM_ROWS:
        raise TooManyClaimsError(
            f"The values match more than {MAX_CLAIM_ROWS} identifier claims; "
            "resolve fewer values or a more specific namespace."
        )
    claimed: dict[str, set[uuid.UUID]] = {}
    for value, entity_id in rows:
        if entity_id is not None:
            claimed.setdefault(value, set()).add(entity_id)
    return claimed


def _unarchived(
    session: Session, *, project_id: uuid.UUID, entity_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids that are not archived, so visibility is asked only about live rows.

    Most claimed entities are retired duplicates; an archived entity is never
    visible, so dropping it here changes no answer and shrinks the visibility
    statement. The select is branch-scoped by the ambient filter.
    """

    rows = session.exec(
        select(Entity.id).where(
            col(Entity.project_id) == project_id,
            col(Entity.id).in_(sorted(entity_ids, key=str)),
            col(Entity.archived_at).is_(None),
        )
    ).all()
    return set(rows)


def _branch_working_copies(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    """Main entity id -> the selected branch's working copy of it, if it has one."""

    branch_id = current_project_branch_id()
    if branch_id is None or not entity_ids:
        return {}
    rows = session.exec(
        select(ProjectBranchChange.logical_resource_id, ProjectBranchChange.resource_id).where(
            col(ProjectBranchChange.branch_id) == branch_id,
            col(ProjectBranchChange.project_id) == project_id,
            col(ProjectBranchChange.resource_kind) == "entity",
            col(ProjectBranchChange.logical_resource_id).in_(sorted(entity_ids, key=str)),
        )
    ).all()
    return {logical: working for logical, working in rows if logical is not None}


def resolve_identifier_values(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    namespace_name: str,
    normalized_values: Sequence[str],
    entity_type: str | None,
    operation: AccessOperation = "read",
) -> dict[str, list[IdentifierCandidate]]:
    """The visible entities answering to each normalized value.

    A value with no live, visible answer maps to an empty list. Survivors are
    run through ``entity_visibility`` (revision membership, branch overlay,
    subject scope, markings, the entity-type filter) so what is reported here
    is exactly what an entity read would let the caller see.
    """

    if not normalized_values:
        return {}
    claimed = _claimed_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        namespace_name=namespace_name,
        normalized_values=normalized_values,
    )
    claimed_ids = {entity_id for ids in claimed.values() for entity_id in ids}
    if not claimed_ids:
        return {value: [] for value in normalized_values}
    survivor_of = survivor_ids(session, project_id=project_id, entity_ids=claimed_ids)
    working = _branch_working_copies(
        session, project_id=project_id, entity_ids=set(survivor_of.values())
    )
    survivor_of = {entity: working.get(final, final) for entity, final in survivor_of.items()}
    live = _unarchived(session, project_id=project_id, entity_ids=set(survivor_of.values()))
    if not live:
        return {value: [] for value in normalized_values}
    visibility = entity_visibility(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        entity_ids=sorted(live, key=str),
        operation=operation,
    )
    # Identity rows only: no ordering, projection or paging machinery, because
    # the answer is a set of ids and the caller orders by its own request.
    visible = {row.entity_id for row in visibility.projection_rows()}
    resolved: dict[str, list[IdentifierCandidate]] = {}
    for value in normalized_values:
        direct: set[uuid.UUID] = set()
        members: dict[uuid.UUID, set[uuid.UUID]] = {}
        for claimed_id in claimed.get(value, ()):
            final = survivor_of[claimed_id]
            if final not in visible:
                continue
            if claimed_id == final or working.get(claimed_id) == final:
                direct.add(final)
            else:
                members.setdefault(final, set()).add(claimed_id)
        resolved[value] = [
            IdentifierCandidate(
                entity_id=entity_id,
                matched_via="direct" if entity_id in direct else "merged_member",
                merged_member_ids=tuple(sorted(members.get(entity_id, ()), key=str)),
            )
            for entity_id in sorted(direct | members.keys(), key=str)
        ]
    return resolved


__all__ = [
    "MAX_CLAIM_ROWS",
    "MAX_RESOLVE_VALUES",
    "IdentifierCandidate",
    "TooManyClaimsError",
    "normalize_values",
    "resolve_identifier_values",
]
