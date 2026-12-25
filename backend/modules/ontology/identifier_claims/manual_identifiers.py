"""Caller-supplied external identifiers for hand-authored entities.

``POST /api/ontology/entities`` accepts ``identifiers`` so a loader can re-run
without duplicating objects. An active identifier claim on a live entity of the
same type, visible from the caller's branch, makes the request return that
entity instead of creating one. The claims are ordinary rows in
``entity_identifier_claims``, so identity resolution, claim health checks and
branch merge treat them like every other identifier evidence.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_identifier_value_locks,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    normalize_identifier_value,
    normalize_namespace_name,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope

MANUAL_IDENTIFIER_SOURCE = "manual.entity_create"
MAX_ENTITY_IDENTIFIERS = 10
_NORMALIZED_VALUE_MAX = 512


class EntityIdentifierInput(BaseModel):
    """One external key for the object, such as a source system's record id."""

    namespace: str = Field(
        pattern=r"^[a-z][a-z0-9_]*$",
        min_length=1,
        max_length=80,
        description="Lowercase snake_case name of the identifier system, e.g. `crm_account_id`.",
    )
    value: str = Field(min_length=1, max_length=_NORMALIZED_VALUE_MAX)

    @model_validator(mode="after")
    def _normalizes(self) -> EntityIdentifierInput:
        normalized = normalize_identifier_value(self.namespace, self.value)
        if len(normalized) > _NORMALIZED_VALUE_MAX:
            raise ValueError(f"identifier value is longer than {_NORMALIZED_VALUE_MAX} characters")
        return self


@dataclass(frozen=True)
class ManualIdentifier:
    namespace_name: str
    raw_value: str
    normalized_value: str


class IdentifierConflictError(Exception):
    """The request's identifiers already name more than one entity."""

    def __init__(self, entity_ids: list[uuid.UUID]) -> None:
        super().__init__(f"identifiers match {len(entity_ids)} different entities")
        self.entity_ids = entity_ids


class IdentifierUnavailableError(PermissionError):
    """An exact match exists but the current principal may not read its record."""


def normalize_manual_identifiers(items: Sequence[EntityIdentifierInput]) -> list[ManualIdentifier]:
    seen: dict[tuple[str, str], ManualIdentifier] = {}
    for item in items:
        namespace = normalize_namespace_name(item.namespace)
        normalized = normalize_identifier_value(namespace, item.value)
        seen.setdefault(
            (namespace, normalized),
            ManualIdentifier(namespace, item.value.strip(), normalized),
        )
    return list(seen.values())


def find_identified_entity(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
    identifiers: Sequence[ManualIdentifier],
) -> Entity | None:
    """The one live entity the identifiers name, read in the caller's branch scope.

    The claim select is branch-scoped by the session's ambient filter, so a
    claim written on a branch is invisible from Main and from sibling branches.
    The entity is resolved through ``visible_scoped_row_or_none`` so a Main
    entity that the selected branch copied resolves to the branch's copy.
    """

    if not identifiers:
        return None
    try:
        with session.begin_nested():
            claimed_ids = (
                session.execute(
                    text(
                        "SELECT lodge_matching_manual_entities(:project,:type,"
                        "CAST(:names AS text[]),"
                        "CAST(:values AS text[]),:branch)"
                    ),
                    {
                        "project": project_id,
                        "type": entity_type,
                        "names": [item.namespace_name for item in identifiers],
                        "values": [item.normalized_value for item in identifiers],
                        "branch": current_project_branch_id(),
                    },
                )
                .scalars()
                .all()
            )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != "42501":
            raise
        raise IdentifierUnavailableError(
            "identifiers name content unavailable to this caller"
        ) from exc
    live: dict[uuid.UUID, Entity] = {}
    for entity_id in claimed_ids:
        if entity_id is None:
            continue
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if (
            entity is not None
            and entity.archived_at is None
            and entity.project_id == project_id
            and entity.entity_type == entity_type
        ):
            live[entity.id] = entity
    if len(live) > 1:
        raise IdentifierConflictError(sorted(live, key=str))
    return next(iter(live.values()), None)


def find_or_lock_identified_entity(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
    identifiers: Sequence[ManualIdentifier],
) -> Entity | None:
    """Return the existing entity, or hold the value locks for a create.

    Read unlocked first so a re-run that finds its entity takes no lock. On a
    miss, lock every (namespace, value) for this entity type and read again:
    a concurrent creator that held the locks has committed by then, so the
    second read sees its entity. The locks are held until COMMIT.
    """

    found = find_identified_entity(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        identifiers=identifiers,
    )
    if found is not None or not identifiers:
        return found
    acquire_identifier_value_locks(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type,
        values=[(item.namespace_name, item.normalized_value) for item in identifiers],
    )
    return find_identified_entity(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        identifiers=identifiers,
    )


def record_manual_identifier_claims(
    session: Session,
    *,
    entity: Entity,
    identifiers: Sequence[ManualIdentifier],
    projection_envelope: ProjectionEnvelope,
) -> None:
    """Record one active claim per identifier on a newly created entity."""

    record_manual_identifier_claims_for_entities(
        session, claims=[(entity, identifiers)], projection_envelope=projection_envelope
    )


def record_manual_identifier_claims_for_entities(
    session: Session,
    *,
    claims: Sequence[tuple[Entity, Sequence[ManualIdentifier]]],
    projection_envelope: ProjectionEnvelope,
) -> None:
    """Record the claims of many newly created entities of one tenant in one write.

    Namespaces are resolved once and the claims flushed once, so a bulk create
    costs a few statements rather than a few per entity.
    """

    names = sorted({item.namespace_name for _, identifiers in claims for item in identifiers})
    if not names:
        return
    tenant_ids = {entity.tenant_id for entity, identifiers in claims if identifiers}
    if len(tenant_ids) != 1:
        raise ValueError("identifier claims are recorded for one tenant at a time")
    namespaces = _active_namespaces(session, tenant_id=tenant_ids.pop(), names=names)
    session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=entity.tenant_id,
                project_id=entity.project_id,
                project_branch_id=entity.project_branch_id,
                entity_id=entity.id,
                entity_type_name=entity.entity_type,
                namespace_id=namespaces[item.namespace_name],
                namespace_name=item.namespace_name,
                raw_value=item.raw_value,
                normalized_value=item.normalized_value,
                source_asset_kind=projection_envelope.source.asset_kind.value,
                source_asset_id=projection_envelope.source.asset_id,
                projection_run_id=projection_envelope.run_id,
                confidence=1.0,
                validation_status="valid",
                metadata_json={"source": MANUAL_IDENTIFIER_SOURCE},
            )
            for entity, identifiers in claims
            for item in identifiers
        ]
    )
    session.flush()


def _active_namespaces(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    names: list[str],
) -> dict[str, uuid.UUID]:
    """Namespace ids by name, registering an unknown name for the tenant.

    A tenant's own row wins over the global registry's. A namespace an admin
    deactivated is refused rather than silently re-created.
    """

    found = _namespace_rows(session, tenant_id=tenant_id, names=names)
    missing = [name for name in names if name not in found]
    if missing:
        session.execute(
            insert(IdentityNamespace)
            .values(
                [
                    {
                        "id": uuid.uuid4(),
                        "tenant_id": tenant_id,
                        "name": name,
                        "display_name": name.replace("_", " ").title(),
                        "description": "Registered by an entity create that supplied it.",
                        "value_kind": "string",
                        "active": True,
                        "metadata_json": {"source": MANUAL_IDENTIFIER_SOURCE},
                    }
                    for name in missing
                ]
            )
            .on_conflict_do_nothing(constraint="uq_identity_namespaces_tenant_name")
        )
        found = _namespace_rows(session, tenant_id=tenant_id, names=names)
    inactive = sorted(name for name, row in found.items() if not row.active)
    if inactive:
        raise InvalidIdentityNamespaceError(f"identity namespace(s) are inactive: {inactive!r}")
    return {name: row.id for name, row in found.items()}


def _namespace_rows(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    names: list[str],
) -> dict[str, IdentityNamespace]:
    scope: ColumnElement[bool] = col(IdentityNamespace.tenant_id).is_(None)
    if tenant_id is not None:
        scope = or_(scope, col(IdentityNamespace.tenant_id) == tenant_id)
    rows: dict[str, IdentityNamespace] = {}
    for row in session.exec(
        select(IdentityNamespace).where(col(IdentityNamespace.name).in_(names), scope)
    ):
        if row.name not in rows or row.tenant_id is not None:
            rows[row.name] = row
    return rows


__all__ = [
    "MANUAL_IDENTIFIER_SOURCE",
    "MAX_ENTITY_IDENTIFIERS",
    "EntityIdentifierInput",
    "IdentifierConflictError",
    "ManualIdentifier",
    "find_identified_entity",
    "find_or_lock_identified_entity",
    "normalize_manual_identifiers",
    "record_manual_identifier_claims",
    "record_manual_identifier_claims_for_entities",
]
