"""Writing and reading ledger rows.

A ledger row is an ``ontology_entity_contributions`` row of kind ``human_edit``
or ``operation`` (see ``kinds``). Writes are one upsert per batch of fields, so
a hot edit path costs one statement, and the unique key
``uq_ontology_entity_contribution_scope`` makes a repeated edit of a field
replace its row.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col

from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause, owner_of
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.project_branch_changes import ProjectBranchChange
from backend.modules.ontology.entity_ledger.fold import (
    LedgerRow,
    action_entries,
    fold_action_writeback,
    fold_user_overrides,
    override_entries,
)
from backend.modules.ontology.entity_ledger.kinds import (
    CREATE_KEY,
    EXTRACTOR_ACTION_WRITE,
    EXTRACTOR_ENTITY_CREATE,
    EXTRACTOR_PROFILE_EDIT,
    HUMAN_EDIT,
    LEDGER_KINDS,
    LEDGER_STATUS,
    OPERATION,
    PROPERTY_KEY_PREFIX,
    SCOPE_ACTION,
    SCOPE_CREATE,
    SCOPE_PROFILE,
)

_UNIQUE_SCOPE = "uq_ontology_entity_contribution_scope"
_TABLE = OntologyEntityContribution.__table__  # type: ignore[attr-defined]


def _upsert(
    session: Session,
    entity: Entity,
    *,
    kind: str,
    scope: str,
    extractor_id: str,
    entries: Mapping[str, Mapping[str, Any]],
) -> None:
    if not entries:
        return
    now = utcnow()
    rows = [
        {
            "id": uuid.uuid4(),
            "created_at": now,
            "updated_at": now,
            "tenant_id": entity.tenant_id,
            "project_id": entity.project_id,
            "project_branch_id": entity.project_branch_id,
            "source_asset_kind": kind,
            "source_asset_id": entity.id,
            "write_scope": scope,
            "contribution_key": key,
            "extractor_id": extractor_id,
            "entity_type": entity.entity_type,
            "entity_name": entity.canonical_name[:512],
            "entity_properties": dict(payload),
            "canonical_entity_id": entity.id,
            "status": LEDGER_STATUS,
            "review_status": "accepted",
        }
        for key, payload in entries.items()
    ]
    statement = pg_insert(_TABLE).values(rows)
    session.execute(
        statement.on_conflict_do_update(
            constraint=_UNIQUE_SCOPE,
            set_={
                "updated_at": statement.excluded.updated_at,
                "entity_type": statement.excluded.entity_type,
                "entity_name": statement.excluded.entity_name,
                "entity_properties": statement.excluded.entity_properties,
                "canonical_entity_id": statement.excluded.canonical_entity_id,
                "extractor_id": statement.excluded.extractor_id,
                "status": statement.excluded.status,
            },
        )
    )


def record_profile_patch(
    session: Session,
    entity: Entity,
    patch: Mapping[str, Any],
    *,
    notes: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Ledger the fields of one profile patch as human edits.

    ``notes`` adds facts to a property's row beside its value, actor and time.
    """

    entries = override_entries(patch)
    for name, note in (notes or {}).items():
        entries[f"{PROPERTY_KEY_PREFIX}{name}"].update(note)
    _upsert(
        session,
        entity,
        kind=HUMAN_EDIT,
        scope=SCOPE_PROFILE,
        extractor_id=EXTRACTOR_PROFILE_EDIT,
        entries=entries,
    )


def record_action_write(
    session: Session,
    entity: Entity,
    *,
    properties: Mapping[str, Any],
    provenance: Mapping[str, Mapping[str, Any]],
) -> None:
    """Ledger the properties one governed operation wrote, with how each was written."""

    _upsert(
        session,
        entity,
        kind=OPERATION,
        scope=SCOPE_ACTION,
        extractor_id=EXTRACTOR_ACTION_WRITE,
        entries=action_entries(properties, provenance),
    )


def record_entity_creation(
    session: Session,
    entity: Entity,
    *,
    kind: str,
    name: str,
    properties: Mapping[str, Any] | None,
    context: str,
    source_document_id: str,
    actor_id: uuid.UUID | None,
) -> None:
    """Ledger the inputs a record was created from, whole.

    ``create_entity`` bounds the name and the context it stores. The ledger
    keeps what the caller gave, so the stored value is derivable from it.
    """

    _upsert(
        session,
        entity,
        kind=kind,
        scope=SCOPE_CREATE,
        extractor_id=EXTRACTOR_ENTITY_CREATE,
        entries={
            CREATE_KEY: {
                "name": name,
                "properties": dict(properties or {}),
                "context": context,
                "source_document_id": source_document_id or None,
                "actor_id": str(actor_id) if actor_id is not None else None,
                "at": entity.created_at.isoformat() if entity.created_at else None,
            }
        },
    )


def logical_entity_ids(session: Session, entities: Iterable[Entity]) -> dict[uuid.UUID, uuid.UUID]:
    """Branch working copy id -> the Main entity it was forked from.

    Entities that are Main's own, or that no branch forked, are absent. The
    branch change ledger records the fork (``logical_resource_id``).
    """

    by_branch: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for entity in entities:
        owner = owner_of(entity)
        if owner is not None:
            by_branch[owner].append(entity.id)
    logical: dict[uuid.UUID, uuid.UUID] = {}
    for branch_id, ids in by_branch.items():
        rows = session.execute(
            select(  # type: ignore[call-overload]
                ProjectBranchChange.resource_id, ProjectBranchChange.logical_resource_id
            )
            .where(col(ProjectBranchChange.branch_id) == branch_id)
            .where(col(ProjectBranchChange.resource_kind) == "entity")
            .where(col(ProjectBranchChange.resource_id).in_(ids))
            .where(
                col(ProjectBranchChange.resource_id) != col(ProjectBranchChange.logical_resource_id)
            )
        ).all()
        logical.update({resource: logical_id for resource, logical_id in rows})
    return logical


def load_ledger_rows(
    session: Session, entities: Iterable[Entity]
) -> dict[uuid.UUID, list[LedgerRow]]:
    """Every ledger row of each entity.

    A branch working copy reads the rows of the Main entity it was forked from
    and then its own; a field the copy edited replaces the inherited row.
    """

    members = list(entities)
    logical = logical_entity_ids(session, members)
    result: dict[uuid.UUID, dict[tuple[str, str | None, str], LedgerRow]] = {
        entity.id: {} for entity in members
    }
    # (scope owner, entity ids whose rows to read, entity ids they answer for)
    reads: list[tuple[uuid.UUID | None, list[uuid.UUID]]] = []
    owners: dict[uuid.UUID | None, list[uuid.UUID]] = defaultdict(list)
    for entity in members:
        owners[owner_of(entity)].append(entity.id)
    reads.extend(owners.items())
    inherited = [logical_id for logical_id in set(logical.values())]
    answers: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for copy_id, logical_id in logical.items():
        answers[logical_id].append(copy_id)
    steps = ([(None, inherited, answers)] if inherited else []) + [
        (branch_id, ids, None) for branch_id, ids in reads
    ]
    for owner, ids, redirect in steps:
        # Core columns: the ambient branch filter must not hide the Main rows
        # a working copy inherits, and the owner is bound explicitly here.
        scope = (
            main_owned_clause(_TABLE.c.project_branch_id)
            if owner is None
            else owned_by_clause(_TABLE.c.project_branch_id, owner)
        )
        rows = session.execute(
            select(
                _TABLE.c.source_asset_id,
                _TABLE.c.source_asset_kind,
                _TABLE.c.write_scope,
                _TABLE.c.contribution_key,
                _TABLE.c.entity_properties,
            )
            .where(_TABLE.c.source_asset_kind.in_(LEDGER_KINDS))
            .where(_TABLE.c.source_asset_id.in_(ids))
            .where(scope)
        ).all()
        for entity_id, kind, scope_name, key, payload in rows:
            row = LedgerRow(kind, scope_name, key, payload or {})
            for target in redirect[entity_id] if redirect else [entity_id]:
                result[target][(kind, scope_name, key)] = row
    return {entity_id: list(rows.values()) for entity_id, rows in result.items()}


def ledger_layers(rows: Iterable[LedgerRow]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(user_overrides, action_writeback)`` for one entity's ledger rows."""

    materialized = list(rows)
    return fold_user_overrides(materialized), fold_action_writeback(materialized)


__all__ = [
    "logical_entity_ids",
    "ledger_layers",
    "load_ledger_rows",
    "record_action_write",
    "record_entity_creation",
    "record_profile_patch",
]
