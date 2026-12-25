"""Which records a person may be linked to, and where a stale link should point.

A person links only to a live record Main owns: an archived record (a merge
loser, a superseded mapping output) or a branch-only record is not one any
rule or reader treats as that person. An existing link can go stale when its
record is archived later, so the read model names the live record that
replaced it: the merge survivor, else the one live record of the same type
holding the same identifier.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from typing import Any, Literal, NamedTuple

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE
from backend.modules.ontology.entity_survivors import MergeChainError, survivor_ids

logger = logging.getLogger(__name__)

LinkState = Literal["live", "merged", "archived", "branch"]


class LinkedRecord(NamedTuple):
    name: str
    type: str
    state: LinkState


def live_record_sql(alias: str) -> str:
    """SQL true for an ``entities`` row a person may be linked to."""

    return f"({alias}.archived_at IS NULL AND {main_owned_sql(alias, table='entities')})"


def link_states(
    session: Session, project_id: uuid.UUID, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, LinkedRecord]:
    """Each readable record's name, type and link state; unreadable ids are absent."""

    ids = list(entity_ids)
    if not ids:
        return {}
    return {
        row.id: LinkedRecord(row.canonical_name, row.entity_type, row.state)
        for row in session.execute(
            text(
                "SELECT e.id, e.canonical_name, e.entity_type, CASE "
                f"WHEN {live_record_sql('e')} THEN 'live' "
                "WHEN e.archived_at IS NULL THEN 'branch' "
                "WHEN e.archived_reason = :merge THEN 'merged' "
                "ELSE 'archived' END AS state "
                "FROM entities e WHERE e.project_id = :project AND e.id = ANY(:ids)"
            ),
            {"project": project_id, "ids": ids, "merge": ARCHIVE_REASON_MERGE},
        )
    }


def _merge_survivors(
    session: Session, project_id: uuid.UUID, merged_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Merged record -> its survivor, for the ids whose merge chain closes."""

    if not merged_ids:
        return {}
    try:
        survivor_of = survivor_ids(session, project_id=project_id, entity_ids=merged_ids)
    except MergeChainError:
        # A corrupt merge chain names no survivor; the identifier match still
        # can, and the People page must not fail over one bad chain.
        logger.warning("person link replacement: merge chain did not close", exc_info=True)
        return {}
    return {entity: survivor for entity, survivor in survivor_of.items() if survivor != entity}


def _same_identifier(
    session: Session, project_id: uuid.UUID, stale_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Stale record -> the one live record of its type sharing an active identifier."""

    if not stale_ids:
        return {}
    tenant_id = session.execute(
        text("SELECT tenant_id FROM projects WHERE id = :project"), {"project": project_id}
    ).scalar_one_or_none()
    # A bound tenant keeps the claim probe on its (tenant, project, namespace,
    # value) index; NULL is the single-tenant case.
    tenant = "other.tenant_id = :tenant" if tenant_id else "other.tenant_id IS NULL"
    active = "{alias}.revoked_at IS NULL AND {alias}.validation_status = 'valid'"
    rows = session.execute(
        text(
            "SELECT s.id AS stale, min(e.id::text)::uuid AS live "
            "FROM entities s "
            "JOIN entity_identifier_claims mine ON mine.entity_id = s.id "
            f" AND {active.format(alias='mine')} "
            f"JOIN entity_identifier_claims other ON {tenant} "
            " AND other.project_id = :project "
            " AND other.namespace_name = mine.namespace_name "
            " AND other.normalized_value = mine.normalized_value "
            f" AND {active.format(alias='other')} AND other.entity_id <> s.id "
            "JOIN entities e ON e.id = other.entity_id "
            f" AND e.entity_type = s.entity_type AND {live_record_sql('e')} "
            "WHERE s.project_id = :project AND s.id = ANY(:ids) "
            "GROUP BY s.id HAVING count(DISTINCT e.id) = 1"
        ),
        {"project": project_id, "tenant": tenant_id, "ids": stale_ids},
    )
    return {row.stale: row.live for row in rows}


def replacements(
    session: Session, project_id: uuid.UUID, states: dict[uuid.UUID, LinkedRecord]
) -> dict[uuid.UUID, uuid.UUID]:
    """Stale record -> the live record to link instead, where one is unambiguous.

    A merged record points at its survivor when the survivor is live. Any
    other stale record points at the single live record of the same type that
    holds one of its active identifiers; none, or more than one, is no answer.
    """

    merged = sorted((e for e, r in states.items() if r.state == "merged"), key=str)
    survivor_of = _merge_survivors(session, project_id, merged)
    survivors = link_states(session, project_id, survivor_of.values())
    found = {
        entity: survivor
        for entity, survivor in survivor_of.items()
        if survivor in survivors and survivors[survivor].state == "live"
    }
    rest = sorted((e for e, r in states.items() if r.state != "live" and e not in found), key=str)
    found.update(_same_identifier(session, project_id, rest))
    return found


def described_links(
    session: Session, project_id: uuid.UUID, entity_ids: list[uuid.UUID]
) -> list[dict[str, Any]]:
    """The person's links for display: state, and the record to repoint a stale one to.

    A record the reader cannot see has no name and reads as live, because
    nothing about it can be shown.
    """

    states = link_states(session, project_id, entity_ids)
    replacing = replacements(session, project_id, states)
    shown = {**link_states(session, project_id, replacing.values()), **states}

    def record(entity_id: uuid.UUID) -> dict[str, Any]:
        row = shown.get(entity_id)
        return {
            "entity_id": entity_id,
            "name": row.name if row else None,
            "type": row.type if row else None,
        }

    links = [
        {
            **record(entity_id),
            "state": states[entity_id].state if entity_id in states else "live",
            "replacement": record(replacing[entity_id]) if entity_id in replacing else None,
        }
        for entity_id in entity_ids
    ]
    links.sort(key=lambda link: ((link["name"] or "").casefold(), str(link["entity_id"])))
    return links


__all__ = [
    "LinkState",
    "LinkedRecord",
    "described_links",
    "link_states",
    "live_record_sql",
    "replacements",
]
