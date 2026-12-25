"""Who may run resolution from one project against another, and what it may read.

A cross-project resolution run matches records of its own (source) project to
records of another (target) project of the same tenant and records each match as
a link: a relationship of the source project whose target is the other project's
record. Nothing writes the target project's rows.

The person who starts the run must, on the source project, read and write the
ontology and configure identity resolution, and, on the target project, read the
ontology. The create route checks this through the credential the person acts
with, so an API key limited to some projects cannot reach past them
(:func:`require_initiator_capabilities`). The worker reads without row-level
security, so it checks again against the run's ``created_by`` when it executes
(:func:`authorize_run`), and reads only the records that person may read on each
side (:class:`RunAccess`): a record with no access requirement, or one whose
access tuple the person sees, exactly as row-level security decides for them.

The link's relationship type is the contract between the two projects: an active
type of the source project whose source side is the run's entity type in the
source project and whose target side names the target project
(:func:`link_type`).

The run finds pairs by name and decides them through the contract's adjudicators
(the binary formula when enabled, then M3, the LLM judge, then people). It has no
identifier or saved-rule lane, so a contract that decides only exact identifiers
and saved rules, or nothing, cannot drive one (:func:`require_adjudicating_strategy`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.cross_project import projects_share_tenant
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.tabular_mapping.materialization.foreign_target_access import (
    foreign_target_access,
)
from backend.modules.project_branches.copy_on_write import branch_kind_scope_clause

#: Capabilities the initiator needs on the source project.
SOURCE_CAPABILITIES = (
    "ontology.data.read",
    "ontology.data.write",
    "ontology.identity_resolution.configure",
)
#: Capabilities the initiator needs on the target project.
TARGET_CAPABILITIES = ("ontology.data.read",)


class CrossProjectRunRefused(PermissionError):
    """The run may not read the target project or link into it now."""


NON_ADJUDICATING_STRATEGY_DETAIL = (
    "A cross-project run matches records by name and decides each pair through the "
    "contract's adjudicators. This contract decides only exact identifiers and saved "
    "rules, or nothing, so it cannot drive one. Choose a scoring path that adjudicates."
)


def require_adjudicating_strategy(strategy: str) -> None:
    """Refuse a contract whose strategy never adjudicates a candidate pair."""

    if strategy in {RESOLUTION_STRATEGY_DETERMINISTIC_ONLY, RESOLUTION_STRATEGY_DISABLED}:
        raise CrossProjectRunRefused(NON_ADJUDICATING_STRATEGY_DETAIL)


@dataclass(frozen=True)
class LinkType:
    """The declared relationship type a match is recorded with."""

    name: str
    source_entity_type: str
    target_entity_type: str
    qualifier_discriminators: list[str] | None


@dataclass(frozen=True)
class RunAccess:
    """The access tuples the initiator sees on each side."""

    source_tuple_ids: frozenset[uuid.UUID]
    target_tuple_ids: frozenset[uuid.UUID]


def link_type(
    session: Session,
    *,
    source_project_id: uuid.UUID,
    target_project_id: uuid.UUID,
    relationship_type: str,
    entity_type_name: str | None,
) -> LinkType:
    """The source project's active type that links ``entity_type_name`` into the target.

    ``None`` accepts the type's own source entity type.
    """

    row = session.exec(
        select(RelationshipTypeDefinition).where(
            col(RelationshipTypeDefinition.project_id) == source_project_id,
            col(RelationshipTypeDefinition.name) == relationship_type,
            branch_kind_scope_clause(RelationshipTypeDefinition, resource_kind="relationship_type"),
            col(RelationshipTypeDefinition.deprecated_at).is_(None),
        )
    ).first()
    if row is None:
        raise CrossProjectRunRefused(
            f"relationship type {relationship_type!r} is not an active type of this project"
        )
    if row.to_type_project_id != target_project_id or row.from_type_project_id is not None:
        raise CrossProjectRunRefused(
            f"relationship type {relationship_type!r} must link this project's records to "
            "records of the target project"
        )
    if entity_type_name is not None and row.from_entity_type != entity_type_name:
        raise CrossProjectRunRefused(
            f"relationship type {relationship_type!r} links {row.from_entity_type!r} "
            f"records, not {entity_type_name!r}"
        )
    return LinkType(
        name=row.name,
        source_entity_type=row.from_entity_type,
        target_entity_type=row.to_entity_type,
        qualifier_discriminators=row.qualifier_discriminators,
    )


def require_projects(
    session: Session, *, source_project_id: uuid.UUID, target_project_id: uuid.UUID
) -> None:
    """Two distinct projects of one tenant."""

    if source_project_id == target_project_id:
        raise CrossProjectRunRefused("the target project must be another project")
    if not projects_share_tenant(session, source_project_id, target_project_id):
        raise CrossProjectRunRefused("the target project is not in this project's tenant")


def require_initiator_capabilities(
    session: Session, *, user: Any, source_project_id: uuid.UUID, target_project_id: uuid.UUID
) -> None:
    """Check a request's caller through the credential they act with.

    ``user`` is the request's ``AuthUser``. A missing capability raises the
    capability gate's own 403/404, which does not confirm the target exists.
    """

    from backend.core.auth.asset_capability import verify_project_capability

    for capability in SOURCE_CAPABILITIES:
        verify_project_capability(session, source_project_id, user, capability)
    for capability in TARGET_CAPABILITIES:
        verify_project_capability(session, target_project_id, user, capability)


def authorize_run(
    session: Session,
    *,
    initiator_id: uuid.UUID | None,
    source_project_id: uuid.UUID,
    target_project_id: uuid.UUID,
) -> RunAccess:
    """Recheck the run's initiator now and return what they may read on each side."""

    from backend.core.authz.resolver import resolve_project_authz

    require_projects(
        session, source_project_id=source_project_id, target_project_id=target_project_id
    )
    user = session.get(User, initiator_id) if initiator_id is not None else None
    if user is None or not user.is_active:
        raise CrossProjectRunRefused("the person who started this run can no longer run it")
    for project_id, capabilities in (
        (source_project_id, SOURCE_CAPABILITIES),
        (target_project_id, TARGET_CAPABILITIES),
    ):
        authz = resolve_project_authz(session, project_id, user)
        if authz is None or not all(authz.can(capability) for capability in capabilities):
            raise CrossProjectRunRefused(
                "the person who started this run can no longer read both projects and "
                "write this one"
            )
    tuples = [
        foreign_target_access(session, project_id=project_id, principals=(user.id,))
        for project_id in (source_project_id, target_project_id)
    ]
    if not all(answer.readable for answer in tuples):
        raise CrossProjectRunRefused("the person who started this run can no longer read both")
    return RunAccess(source_tuple_ids=tuples[0].tuple_ids, target_tuple_ids=tuples[1].tuple_ids)


__all__ = [
    "SOURCE_CAPABILITIES",
    "TARGET_CAPABILITIES",
    "CrossProjectRunRefused",
    "LinkType",
    "RunAccess",
    "authorize_run",
    "link_type",
    "NON_ADJUDICATING_STRATEGY_DETAIL",
    "require_adjudicating_strategy",
    "require_initiator_capabilities",
    "require_projects",
]
