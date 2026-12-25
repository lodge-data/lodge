"""The decision ledger against the recorded memberships of the active revision.

An accepted decision joins two entities and a protected rejection (a cannot-link)
keeps them apart. The active revision's effective memberships must say the same.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.ontology.rebuild_compare.report import (
    CANNOT_LINK_BROKEN,
    DECISION_NOT_IN_FORCE,
    MEMBERSHIP_DECISION_NOT_ACCEPTED,
    Mismatch,
    Report,
)

_REVISION = "CAST(:revision AS uuid)"


def _canonicals(
    connection: Connection, revision: str, params: dict[str, Any], ids: list[uuid.UUID]
) -> dict[Any, Any]:
    rows = connection.execute(
        text(
            f"""SELECT member_entity_id, canonical_entity_id
                FROM entity_graph_effective_memberships
                WHERE revision_id = {revision} AND member_entity_id = ANY(:ids)"""
        ),
        {**params, "ids": ids},
    )
    return {member: canonical for member, canonical in rows}


def compare_decisions(
    connection: Connection,
    project_id: uuid.UUID,
    report: Report,
    *,
    batch_size: int,
    branch_id: uuid.UUID | None = None,
    revision_id: uuid.UUID | None = None,
) -> None:
    revision = _REVISION
    scope = (
        main_owned_sql(None, table="entity_resolution_decisions")
        if branch_id is None
        else "project_branch_id = :branch"
    )
    params: dict[str, Any] = {"project": project_id, "branch": branch_id, "revision": revision_id}
    after = uuid.UUID(int=0)
    while True:
        rows = connection.execute(
            text(
                f"""SELECT id, status, source_entity_id, candidate_entity_id
                   FROM entity_resolution_decisions
                   WHERE project_id = :project AND {scope} AND id > :after
                     AND source_entity_id IS NOT NULL AND candidate_entity_id IS NOT NULL
                     AND (status = 'accepted' OR (status = 'rejected' AND protected))
                   ORDER BY id LIMIT :limit"""
            ),
            {**params, "after": after, "limit": batch_size},
        ).all()
        if not rows:
            break
        after = rows[-1][0]
        ends = list({end for row in rows for end in (row[2], row[3])})
        canonical = _canonicals(connection, revision, params, ends)
        for decision_id, status, source, candidate in rows:
            report.decisions_checked += 1
            same = canonical.get(source, source) == canonical.get(candidate, candidate)
            if status == "accepted" and not same:
                report.mismatches.append(
                    Mismatch(source, f"decision.{decision_id}", DECISION_NOT_IN_FORCE)
                )
            if status == "rejected" and same:
                report.mismatches.append(
                    Mismatch(source, f"decision.{decision_id}", CANNOT_LINK_BROKEN)
                )
    for (member,) in connection.execute(
        text(
            f"""SELECT m.member_entity_id
               FROM entity_graph_revision_memberships m
               JOIN entity_resolution_decisions d ON d.id = m.source_decision_id
               WHERE m.revision_id = {revision}
                 AND m.canonical_entity_id IS DISTINCT FROM m.member_entity_id
                 AND d.status <> 'accepted'"""
        ),
        params,
    ):
        report.mismatches.append(
            Mismatch(member, "membership.decision", MEMBERSHIP_DECISION_NOT_ACCEPTED)
        )
    report.memberships_without_decision = connection.execute(
        text(
            f"""SELECT count(*)
               FROM entity_graph_effective_memberships m
               WHERE m.revision_id = {revision}
                 AND m.canonical_entity_id <> m.member_entity_id
                 AND m.source_decision_id IS NULL"""
        ),
        params,
    ).scalar_one()
