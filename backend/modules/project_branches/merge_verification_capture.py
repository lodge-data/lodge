"""Capture a merge-verification view: the sampled resources, read as the app reads them.

The same read functions the endpoints call, run with the ambient branch scope
the caller selected (the branch before the flip, Main after it), for:

- each sampled entity: whether the Library lists it, its detail (name, type,
  aliases, properties, mention and merged-record totals), its merged member
  names, its relationship window and total, its time-series properties and,
  for the first ``search_limit`` entities, a name search;
- each sampled datatable and file;
- the Library's counts per asset kind and per entity type (whole-project
  aggregates, each under ``LIBRARY_TIMEOUT_MS``).

Every surface is keyed by the Main id, so the two sides line up. Values carry
no row ids of their own except inside properties, which the caller maps
through ``merge_views.Normalizer``. Each read is one batch over the sample;
per-entity work stops at ``deadline`` and ``Capture.entities`` says which
entities were read.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.workspace_facet_counts import kind_facet_counts
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entities_by_id, entity_visibility
from backend.modules.ontology.read_model_entities import (
    active_entity_aggregates,
    active_entity_aggregates_by_type,
)
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_windows_for_entities,
)
from backend.modules.ontology.resolution.helpers import merged_member_names
from backend.modules.ontology.timeseries.catalog import (
    list_direct_observations_by_entity,
    list_entity_timeseries_refs,
    summarize_timeseries_sources,
)
from backend.modules.project_branches.main_references import (
    bounded_statement,
    is_statement_timeout,
)
from backend.modules.project_branches.merge_verification_sample import SampledEntity

#: Relationship rows compared per entity; past it only the total is compared.
RELATIONSHIP_LIMIT = 100
LIBRARY_TIMEOUT_MS = 5_000
_ORDER = parse_entity_order("name", definitions_by_name={})


@dataclass
class Capture:
    view: dict[str, Any] = field(default_factory=dict)
    #: Main ids of the entities read before the deadline.
    entities: list[uuid.UUID] = field(default_factory=list)
    #: Main id -> name, for readable differences.
    labels: dict[uuid.UUID, str] = field(default_factory=dict)
    complete: bool = True
    #: Surfaces not read within the budget.
    skipped: list[str] = field(default_factory=list)


def entity_key(main_id: uuid.UUID, surface: str) -> str:
    return f"entity:{main_id}/{surface}"


def capture_view(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entities: Sequence[SampledEntity],
    datatables: Sequence[tuple[uuid.UUID, uuid.UUID]],
    files: Sequence[tuple[uuid.UUID, uuid.UUID]],
    branch: bool,
    deadline: float,
    search_limit: int,
    library: bool = True,
) -> Capture:
    """Read the sample as the branch (``branch=True``: copy ids) or as Main.

    Entities come first; the Library counts use what is left of the budget,
    and a count that does not fit is listed in ``Capture.skipped``.
    """

    capture = Capture()
    _assets(capture, session, datatables, files, branch=branch)
    ids = {(entity.branch_id if branch else entity.main_id): entity for entity in entities}
    _entities(capture, session, project_id, tenant_id, ids, deadline)
    for read_id, entity in list(ids.items())[:search_limit]:
        if time.monotonic() >= deadline:
            capture.skipped.append("search")
            break
        if entity.main_id in capture.labels:
            capture.view[entity_key(entity.main_id, "search")] = _search(
                session,
                project_id,
                tenant_id,
                {read_id, entity.main_id},
                capture.labels[entity.main_id],
            )
    if library:
        _library(capture, session, project_id, tenant_id, deadline)
    return capture


def _library(
    capture: Capture,
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    deadline: float,
) -> None:
    """Library counts: whole-project aggregates, so each is bounded on its own."""

    reads = {
        "library/kinds": lambda: {
            kind.value: count
            for kind, count in sorted(kind_facet_counts(session, project_id).items())
        },
        "library/entity_types": lambda: {
            name: aggregate.count
            for name, aggregate in sorted(
                active_entity_aggregates_by_type(
                    session, project_id=project_id, tenant_id=tenant_id, world_only=True
                ).items()
            )
        },
    }
    for key, read in reads.items():
        remaining_ms = int((deadline - time.monotonic()) * 1000)
        if remaining_ms <= 0:
            capture.skipped.append(key)
            continue
        try:
            with bounded_statement(session, min(remaining_ms, LIBRARY_TIMEOUT_MS)):
                capture.view[key] = read()
        except OperationalError as exc:
            if not is_statement_timeout(exc):
                raise
            capture.skipped.append(key)


def _entities(
    capture: Capture,
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    ids: dict[uuid.UUID, SampledEntity],
    deadline: float,
) -> None:
    """Every surface of every sampled entity, each read batched over the sample.

    The relationship windows are one batched read (``_windows``): the
    per-entity window costs a bundle scan per entity on a large project.
    """

    read_ids = list(ids)
    listed = {
        row.entity_id
        for row in entity_visibility(
            session, project_id=project_id, tenant_id=tenant_id, entity_ids=read_ids
        ).page(order=_ORDER, limit=max(1, len(read_ids)))
    }
    rows = {entity.id: entity for entity in entities_by_id(session, read_ids)}
    aggregates = active_entity_aggregates(session, project_id=project_id, entity_ids=read_ids)
    refs = list_entity_timeseries_refs(
        session, entity_ids=read_ids, project_id=project_id, tenant_id=tenant_id
    )
    observations = list_direct_observations_by_entity(
        session, entity_ids=read_ids, tenant_id=tenant_id
    )
    visible = [read_id for read_id in read_ids if read_id in rows]
    windows = (
        relationship_read_model_windows_for_entities(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=visible,
            limit_per_entity=RELATIONSHIP_LIMIT,
            operation="read",
        )
        if visible
        else {}
    )
    for read_id, sampled in ids.items():
        if time.monotonic() >= deadline:
            capture.complete = False
            return
        main_id = sampled.main_id
        row = rows.get(read_id)
        capture.view[entity_key(main_id, "listed")] = read_id in listed
        capture.entities.append(main_id)
        if row is None:
            capture.view[entity_key(main_id, "detail")] = None
            continue
        capture.labels.setdefault(main_id, row.canonical_name)
        aggregate = aggregates.get(read_id)
        capture.view[entity_key(main_id, "detail")] = _plain(
            {
                "name": row.canonical_name,
                "entity_type": row.entity_type,
                "aliases": sorted(row.aliases or []),
                "properties": row.properties or {},
                "mention_count": int(row.mention_count or 0)
                + (aggregate.merged_mentions if aggregate else 0),
                "merged_record_count": 1 + (aggregate.merged_records if aggregate else 0),
            }
        )
        capture.view[entity_key(main_id, "members")] = sorted(
            merged_member_names(
                session, tenant_id=row.tenant_id, project_id=project_id, entity_id=read_id
            )
        )
        window = windows.get(read_id)
        capture.view[entity_key(main_id, "relationships")] = (
            None
            if window is None
            else {
                "total": window.total,
                "rows": None
                if window.has_more
                else sorted((_relationship(item) for item in window.rows), key=repr),
            }
        )
        capture.view[entity_key(main_id, "timeseries")] = [
            {
                "property": summary.property_name,
                "value_type": summary.value_type,
                "source_kind": summary.source_kind,
                "source_count": summary.source_count,
            }
            for summary in summarize_timeseries_sources(
                refs.get(read_id, []), observations.get(read_id, []), project_id=project_id
            )
        ]


def _relationship(row: dict[str, Any]) -> dict[str, Any]:
    return _plain(
        {
            "type": row.get("relationship_type"),
            "direction": row.get("direction"),
            "entity": row.get("entity_name"),
            "entity_type": row.get("entity_type"),
            "properties": row.get("properties") or {},
            "valid_from": row.get("valid_from"),
            "valid_to": row.get("valid_to"),
        }
    )


def _search(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: set[uuid.UUID],
    name: str | None,
) -> dict[str, Any] | None:
    """Whether a Library name search finds the entity, and how many hits it has."""

    if not name:
        return None
    hits = entity_visibility(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        world_only=True,
        search_query=name,
    ).page(order=_ORDER, limit=20, include_total=True)
    return {
        "found": any(hit.entity_id in entity_ids for hit in hits),
        "total": hits[0].total_count if hits else 0,
    }


def _assets(
    capture: Capture,
    session: Session,
    datatables: Sequence[tuple[uuid.UUID, uuid.UUID]],
    files: Sequence[tuple[uuid.UUID, uuid.UUID]],
    *,
    branch: bool,
) -> None:
    def read_ids(pairs: Sequence[tuple[uuid.UUID, uuid.UUID]]) -> dict[uuid.UUID, uuid.UUID]:
        return {(branch_id if branch else main_id): main_id for branch_id, main_id in pairs}

    tables = read_ids(datatables)
    found_tables = {
        row.id: row
        for row in session.exec(select(DataTable).where(col(DataTable.id).in_(list(tables))))
    }
    for read_id, main_id in tables.items():
        table = found_tables.get(read_id)
        capture.view[f"datatable:{main_id}"] = (
            None
            if table is None
            else {
                "name": table.display_name,
                "status": table.status,
                "archived": table.archived_at is not None,
                "row_count": table.row_count,
                "columns": [column.get("name") for column in table.columns or []],
            }
        )
    blobs = read_ids(files)
    found_files = {
        row.id: row
        for row in session.exec(select(FileAsset).where(col(FileAsset.id).in_(list(blobs))))
    }
    for read_id, main_id in blobs.items():
        blob = found_files.get(read_id)
        capture.view[f"file:{main_id}"] = (
            None
            if blob is None
            else {
                "name": blob.name,
                "filename": blob.filename,
                "content_type": blob.content_type,
                "size_bytes": blob.size_bytes,
                "content_hash": blob.content_hash,
                "archived": blob.archived_at is not None,
                "deleted": blob.deleted_at is not None,
            }
        )


def _plain(value: Any) -> Any:
    """JSON-safe: the verification report stores what it compared."""

    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


__all__ = ["Capture", "RELATIONSHIP_LIMIT", "capture_view", "entity_key"]
