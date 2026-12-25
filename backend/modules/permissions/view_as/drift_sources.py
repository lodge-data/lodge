"""Names for what the evidence of a persona's access drift points at.

``drift_evidence`` reads which inputs moved. This module adds the sync run and
sheet behind each one, the records involved, and the people who acted.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.permissions.view_as.drift_evidence import Found, SourceRun, as_utc

# A write can land a moment after its run is marked complete, as value history allows.
_RUN_SLACK = timedelta(seconds=90)


def _runs(
    session: Session, project_id: uuid.UUID, mapping_ids: set[uuid.UUID], since: datetime
) -> dict[uuid.UUID, list[tuple[datetime, datetime | None, str]]]:
    """Each mapping's runs that overlap the window, in start order."""
    found: dict[uuid.UUID, list[tuple[datetime, datetime | None, str]]] = defaultdict(list)
    for row in session.execute(
        text(
            "SELECT mapping_id, started_at, completed_at, id FROM "
            "tabular_ontology_materialization_runs WHERE project_id = :p "
            "AND mapping_id = ANY(CAST(:ids AS uuid[])) "
            f"AND {main_owned_sql(None)} AND (completed_at IS NULL OR completed_at >= :since) "
            "ORDER BY started_at"
        ),
        {
            "p": project_id,
            "ids": sorted(str(value) for value in mapping_ids),
            "since": since - _RUN_SLACK,
        },
    ).all():
        found[row.mapping_id].append(
            (
                as_utc(row.started_at),
                as_utc(row.completed_at) if row.completed_at else None,
                str(row.id),
            )
        )
    return found


def _run_at(runs: list[tuple[datetime, datetime | None, str]], moment: datetime) -> str:
    """The run that was writing at ``moment``, or empty when no run was."""
    at = as_utc(moment)
    for started, finished, run_id in reversed(runs):
        if started <= at and (finished is None or at <= finished + _RUN_SLACK):
            return run_id
    return ""


def describe_sources(
    session: Session, project_id: uuid.UUID, found: Found, records: Iterable[uuid.UUID] = ()
) -> None:
    """Name the sync run, sheet and records the evidence points at, and who acted.

    ``records`` are further records to name: those the keys involved stand for.
    """
    followed = found.followed.evidence() if found.followed is not None else []
    every = [*found.ended, *found.added, *found.values, *found.confirmed, *followed]
    mapping_ids = {item.mapping_id for item in every if item.mapping_id is not None}
    if mapping_ids:
        named = {
            row.id: (str(row.datatable_id), row.table_name or row.name, row.name)
            for row in session.execute(
                text(
                    "SELECT m.id, m.name, m.datatable_id, t.display_name AS table_name "
                    "FROM tabular_ontology_mappings m LEFT JOIN data_tables t "
                    "ON t.id = m.datatable_id AND t.project_id = m.project_id "
                    "WHERE m.project_id = :p AND m.id = ANY(CAST(:ids AS uuid[]))"
                ),
                # Mapping ids in evidence come from link properties, which a
                # writer can set: only this project's mappings are named.
                {"p": project_id, "ids": sorted(str(value) for value in mapping_ids)},
            ).all()
        }
        runs = _runs(session, project_id, mapping_ids, found.since)
        for item in every:
            if item.mapping_id is None or item.mapping_id not in named:
                continue
            table_id, table_name, mapping_name = named[item.mapping_id]
            found.runs[(str(item.mapping_id), item.at.isoformat())] = SourceRun(
                _run_at(runs.get(item.mapping_id, []), item.at), table_id, table_name, mapping_name
            )
    record_ids = {
        value
        for item in every
        for value in (*item.record_ids, item.from_id, item.to_id)
        if value is not None
    } | set(records)
    if record_ids:
        found.records.update(
            (row.id, (row.canonical_name, row.kind))
            for row in session.execute(
                text(
                    "SELECT e.id, e.canonical_name, coalesce(lower(d.display_name), "
                    "replace(e.entity_type, '_', ' ')) AS kind FROM entities e "
                    "LEFT JOIN entity_type_definitions d ON d.project_id = e.project_id "
                    "AND d.name = e.entity_type AND "
                    f"{main_owned_sql('d', table='entity_type_definitions')} "
                    "WHERE e.project_id = :p AND e.id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"p": project_id, "ids": sorted(str(value) for value in record_ids)},
            ).all()
        )
    users = {
        item.actor.split(":", 1)[1]
        for item in [*every, *found.rule_edits]
        if item.actor and item.actor.startswith("user:")
    }
    if users:
        found.actors.update(
            (f"user:{row.id}", row.display_name or row.email)
            for row in session.execute(
                text(
                    "SELECT id, display_name, email FROM users WHERE id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": sorted(users)},
            ).all()
        )


__all__ = ["describe_sources"]
