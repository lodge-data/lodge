"""A source row's value across the table versions its mapping read.

Mapping runs overwrite a property's provenance in place, so the stored record
keeps only the value now in force. The values before it survive in the source
table's versions: each completed run names the version it read. This module
reads the row in those versions, newest first, a bounded page at a time, and
reports each point where the cell changed, appeared or disappeared, with the
run that carried the change into Lodge.

Versions with identical content are read once: an unchanged re-sync cannot
change the cell. A version Lodge no longer keeps ends the scan, and the answer
says so rather than guessing what it held.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.core.tables.row_origin import find_row
from backend.core.tables.storage.tiered_read import TieredReadError
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets import AssetKind
from backend.modules.ontology.value_history.branch_lineage import inherited, unhooked
from backend.modules.ontology.value_history.causes import (
    COMPLETED,
    Causes,
    RunWindow,
    Viewer,
    utc,
)
from backend.modules.permissions.data_access.record_admission import withheld_fields

#: Table versions read per page, across every source row of the value.
VERSIONS_PER_PAGE = 12
_MAX_CURSOR = 4096


class CursorError(ValueError):
    """A cursor this read did not issue."""


def decode_cursor(cursor: str | None) -> dict[str, str]:
    """``{contribution id: run id to resume at}``; an empty map starts over."""

    if not cursor:
        return {}
    if len(cursor) > _MAX_CURSOR:
        raise CursorError("The history cursor is not valid.")
    try:
        decoded = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise CursorError("The history cursor is not valid.") from exc
    if not isinstance(decoded, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in decoded.items()
    ):
        raise CursorError("The history cursor is not valid.")
    return decoded


def encode_cursor(positions: dict[str, str]) -> str | None:
    if not positions:
        return None
    return base64.urlsafe_b64encode(json.dumps(positions, sort_keys=True).encode()).decode()


def mapped_column(mapping: TabularOntologyMapping, property_name: str) -> str | None:
    """The source column the mapping writes ``property_name`` from now."""

    config = mapping.mapping_config or {}
    if property_name == "canonical_name":
        name_column = config.get("name_column")
        return name_column if isinstance(name_column, str) else None
    for item in config.get("property_mappings") or []:
        if isinstance(item, dict) and item.get("property") == property_name:
            column = item.get("column")
            return column if isinstance(column, str) else None
    return None


@dataclass(frozen=True)
class _Read:
    run: TabularOntologyMaterializationRun
    previous: TabularOntologyMaterializationRun | None
    found: bool
    value: Any


@dataclass
class SourceScan:
    """What the scan found for one value: events, coverage and where to resume."""

    events: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    resume: dict[str, str]
    withheld: bool


def _runs_newest_first(
    session: Session, mapping_id: uuid.UUID, resume_at: uuid.UUID | None
) -> list[TabularOntologyMaterializationRun]:
    Run = TabularOntologyMaterializationRun
    statement = select(Run).where(
        col(Run.mapping_id) == mapping_id, col(Run.status) == COMPLETED, inherited(Run)
    )
    if resume_at is not None:
        anchor = session.exec(
            unhooked(select(Run).where(col(Run.id) == resume_at, inherited(Run)))
        ).first()
        if anchor is None or anchor.mapping_id != mapping_id:
            raise CursorError("The history cursor is not valid.")
        statement = statement.where(
            (col(Run.started_at) < anchor.started_at)
            | ((col(Run.started_at) == anchor.started_at) & (col(Run.id) <= anchor.id))
        )
    # Twice the page plus one: identical versions are skipped without a read,
    # and the run before the oldest read names that read's previous version.
    return list(
        session.exec(
            unhooked(
                statement.order_by(col(Run.started_at).desc(), col(Run.id).desc()).limit(
                    VERSIONS_PER_PAGE * 8 + 1
                )
            )
        ).all()
    )


def _cell(
    session: Session, table: DataTable, identity: dict, column: str, tx: uuid.UUID
) -> tuple[bool, Any]:
    found, _served = find_row(session, table, identity, tx)
    if found is None:
        return False, None
    return True, found.values.get(column)


def scan_contribution(
    session: Session,
    contribution: EntityTabularContribution,
    column: str,
    table: DataTable,
    resume_at: uuid.UUID | None,
    budget: int,
) -> tuple[list[_Read], uuid.UUID | None, bool]:
    """Reads the row newest first.

    Returns the reads, the run the next page starts at (inclusive, so its
    first read is the version this page's oldest read compares against), and
    whether older versions are no longer kept.
    """

    runs = _runs_newest_first(session, contribution.mapping_id, resume_at)
    fingerprints = {
        tx.id: tx.content_fingerprint
        for tx in session.exec(
            select(DataTableTransaction).where(
                col(DataTableTransaction.id).in_(
                    [run.source_transaction_id for run in runs if run.source_transaction_id]
                )
            )
        ).all()
    }
    identity = dict(contribution.identity_values or {})
    reads: list[_Read] = []
    last_tx: uuid.UUID | None = None
    last_fingerprint: str | None = None
    for index, run in enumerate(runs):
        tx = run.source_transaction_id
        previous = runs[index + 1] if index + 1 < len(runs) else None
        if tx is None:
            continue
        fingerprint = fingerprints.get(tx)
        same = tx == last_tx or (fingerprint is not None and fingerprint == last_fingerprint)
        if same and reads:
            # The same content again: the earlier run read what the later one did.
            reads[-1] = _Read(reads[-1].run, previous, reads[-1].found, reads[-1].value)
            continue
        if len(reads) >= budget:
            return reads, reads[-1].run.id, False
        try:
            found, value = _cell(session, table, identity, column, tx)
        except TieredReadError:
            return reads, None, True
        reads.append(_Read(run, previous, found, value))
        last_tx, last_fingerprint = tx, fingerprint
        if not found:
            # Before a version without the row, the row did not feed this value.
            return reads, None, False
    if len(runs) > VERSIONS_PER_PAGE * 8:
        # Every run after the oldest read stored the same content; resume at the
        # last one, which holds that content too.
        return reads, runs[-1].id, False
    return reads, None, False


def _events(reads: list[_Read], causes: Causes, source: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for newer, older in zip(reads, reads[1:]):
        cause = causes.mapping_run(RunWindow(newer.run, newer.previous))
        if newer.found and older.found and newer.value != older.value:
            events.append(_event("source_change", newer, older, cause, source))
        elif newer.found and not older.found:
            events.append(_event("source_row_added", newer, None, cause, source))
        elif older.found and not newer.found:
            events.append(_event("source_row_removed", newer, older, cause, source))
    return events


def _event(
    kind: str, newer: _Read, older: _Read | None, cause: dict, source: dict
) -> dict[str, Any]:
    return {
        "at": utc(newer.run.completed_at),
        "kind": kind,
        "value": newer.value if newer.found else None,
        "value_known": newer.found,
        "previous_value": older.value if older is not None and older.found else None,
        "previous_known": older is not None and older.found,
        "cause": cause,
        "source": source,
        "note": None,
    }


def scan_sources(
    session: Session,
    viewer: Viewer,
    causes: Causes,
    entity_ids: list[uuid.UUID],
    property_name: str,
    positions: dict[str, str],
) -> SourceScan:
    """The source-version events of one property across every source row feeding it."""

    contributions = session.exec(
        select(EntityTabularContribution)
        .where(
            col(EntityTabularContribution.entity_id).in_(entity_ids),
            col(EntityTabularContribution.relationship_key).is_(None),
        )
        .order_by(col(EntityTabularContribution.created_at), col(EntityTabularContribution.id))
    ).all()
    events: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    resume: dict[str, str] = {}
    withheld = False
    budget = VERSIONS_PER_PAGE
    for contribution in contributions:
        key = str(contribution.id)
        if positions and key not in positions:
            continue  # finished on an earlier page
        mapping = session.get(TabularOntologyMapping, contribution.mapping_id)
        column = mapped_column(mapping, property_name) if mapping else None
        table = session.get(DataTable, contribution.datatable_id)
        if column is None or table is None:
            continue
        readable = (
            viewer.reads_tables
            and bool(viewer.sees(session, [(AssetKind.DATATABLE, table.id)]))
            and column
            not in withheld_fields(
                session, table.project_id, AssetKind.DATATABLE, [table.id], "read"
            ).get(table.id, frozenset())
        )
        if not readable:
            withheld = True
            continue
        source = {
            "table_id": str(table.id),
            "name": table.display_name,
            "column": column,
            "row_key": contribution.row_key,
            "mapping_id": str(contribution.mapping_id),
        }
        resume_at = _resume_run(positions.get(key))
        if budget < 2:
            # A page must read past its overlap version to make progress.
            resume[key] = positions.get(key) or ""
            continue
        reads, next_run, expired = scan_contribution(
            session, contribution, column, table, resume_at, budget
        )
        budget -= len(reads)
        events.extend(_events(reads, causes, source))
        oldest = reads[-1] if reads else None
        sources.append(
            source
            | {
                "checked_back_to": utc(oldest.run.completed_at) if oldest else None,
                "older_versions_gone": expired,
                "row_first_read": oldest is not None and not oldest.found,
            }
        )
        if next_run is not None:
            resume[key] = str(next_run)
    return SourceScan(events=events, sources=sources, resume=resume, withheld=withheld)


def _resume_run(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise CursorError("The history cursor is not valid.") from exc


__all__ = [
    "VERSIONS_PER_PAGE",
    "CursorError",
    "SourceScan",
    "decode_cursor",
    "encode_cursor",
    "mapped_column",
    "scan_sources",
]
