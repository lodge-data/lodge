"""The mentions folded into an entity: its source contributions and its creation row."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import String, cast, select
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause, owner_of
from backend.core.ontology.registry.mention_fold import Mention, mention_document, naive_utc
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.ontology.entity_ledger.fold import LedgerRow
from backend.modules.ontology.entity_ledger.kinds import LEDGER_KINDS, SCOPE_CREATE
from backend.modules.ontology.entity_ledger.store import logical_entity_ids

PROJECTED = "projected"
_TABLE = OntologyEntityContribution.__table__  # type: ignore[attr-defined]


def contribution_mention(contribution: Any) -> Mention:
    """The mention a contribution row (or a Core row of its columns) stands for."""

    return Mention(
        order=(naive_utc(contribution.created_at), str(contribution.id)),
        properties=dict(contribution.entity_properties or {}),
        context=contribution.evidence_text or "",
        document=mention_document(contribution.source_asset_kind, contribution.source_asset_id),
    )


def create_mention(entity_id: uuid.UUID, ledger: Iterable[LedgerRow]) -> Mention | None:
    """The mention a record's creation row stands for, ordered by its creation time."""

    for row in ledger:
        if row.write_scope == SCOPE_CREATE:
            payload = row.payload
            at = payload.get("at")
            return Mention(
                order=(
                    naive_utc(datetime.fromisoformat(at)) if at else datetime.min,
                    str(entity_id),
                ),
                properties=dict(payload.get("properties") or {}),
                context=payload.get("context") or "",
                document=payload.get("source_document_id") or None,
            )
    return None


def load_mentions(
    session: Session,
    entity: Entity,
    ledger: Iterable[LedgerRow],
    *,
    exclude: uuid.UUID | None = None,
) -> list[Mention]:
    """Every mention of ``entity`` (and of the Main entity a branch copy forked from)."""

    logical = logical_entity_ids(session, [entity]).get(entity.id)
    reads = [(entity.id, owner_of(entity))]
    if logical is not None:
        reads.insert(0, (logical, None))
    mentions: list[Mention] = []
    for entity_id, owner in reads:
        scope = (
            main_owned_clause(_TABLE.c.project_branch_id)
            if owner is None
            else owned_by_clause(_TABLE.c.project_branch_id, owner)
        )
        rows = session.execute(
            select(
                _TABLE.c.id,
                _TABLE.c.created_at,
                _TABLE.c.evidence_text,
                _TABLE.c.source_asset_kind,
                _TABLE.c.source_asset_id,
                _TABLE.c.entity_properties,
            )
            .where(_TABLE.c.canonical_entity_id == entity_id)
            .where(_TABLE.c.status == PROJECTED)
            .where(_TABLE.c.source_asset_kind.not_in(LEDGER_KINDS))
            .where(scope)
        ).all()
        mentions += [contribution_mention(row) for row in rows if row.id != exclude]
    created = create_mention(entity.id, ledger)
    return [*mentions, created] if created else mentions


def latest_prior_order(
    session: Session,
    entity: Entity,
    ledger: Iterable[LedgerRow],
    *,
    exclude: uuid.UUID | None = None,
) -> tuple[datetime, str] | None:
    """The greatest mention order among ``entity``'s other mentions, from one indexed read.

    ``ix_oec_canonical_created`` answers the newest projected contribution of
    each entity id directly, so this does not grow with the number of mentions.
    """

    logical = logical_entity_ids(session, [entity]).get(entity.id)
    reads = [(entity.id, owner_of(entity))]
    if logical is not None:
        reads.insert(0, (logical, None))
    newest: list[tuple[datetime, str]] = []
    for entity_id, owner in reads:
        scope = (
            main_owned_clause(_TABLE.c.project_branch_id)
            if owner is None
            else owned_by_clause(_TABLE.c.project_branch_id, owner)
        )
        statement = (
            select(_TABLE.c.created_at, _TABLE.c.id)
            .where(_TABLE.c.canonical_entity_id == entity_id)
            .where(_TABLE.c.status == PROJECTED)
            .where(_TABLE.c.source_asset_kind.not_in(LEDGER_KINDS))
            .where(scope)
            .order_by(_TABLE.c.created_at.desc(), cast(_TABLE.c.id, String).collate("C").desc())
            .limit(1)
        )
        if exclude is not None:
            statement = statement.where(_TABLE.c.id != exclude)
        row = session.execute(statement).first()
        if row is not None:
            newest.append((naive_utc(row.created_at), str(row.id)))
    created = create_mention(entity.id, ledger)
    if created:
        newest.append(created.order)
    return max(newest) if newest else None
