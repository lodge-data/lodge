"""Batch enrichment helpers for asset workspace descriptors."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.modules.assets.avatar_bindings import bound_image_urls
from backend.modules.assets.avatars import avatar_serve_url
from backend.modules.assets.descriptor import AssetRefLabel, AssetTagView, AssetThumbnailHint
from backend.modules.assets.types import AssetKind


def apply_workspace_avatars(
    session: Session,
    project_id: uuid.UUID,
    rows: list[dict],
    avatar_map: dict[tuple[str, uuid.UUID], str],
) -> None:
    """Stamp uploaded or property-bound avatar URLs onto workspace rows."""

    for row in rows:
        row["avatar_url"] = avatar_map.get((row["kind"], row["id"]))

    unresolved = [
        row for row in rows if row["kind"] == AssetKind.ENTITY.value and not row["avatar_url"]
    ]
    if not unresolved:
        return
    bound = bound_image_urls(session, project_id, [row["id"] for row in unresolved])
    for row in unresolved:
        if row["id"] in bound:
            row["avatar_url"] = avatar_serve_url(row["kind"], row["id"])


def load_visible_project_asset_rows(
    session: Session,
    project_id: uuid.UUID,
    refs: Iterable[tuple[str, uuid.UUID]],
) -> list[dict]:
    """Normalized rows for ``refs`` that the caller may list in this project.

    One visibility path for every by-reference read: same project, readable
    on the session (row-level security on each asset table), and not an
    entity merged away by the active revision. Rows come back unordered.
    """
    from backend.modules.assets.registry import get_kind
    from backend.modules.assets.workspace_query import _kind_selects
    from backend.modules.ontology.read_model_entities import active_revision_member_ids

    ids_by_kind: dict[str, list[uuid.UUID]] = {}
    for kind, ref_id in refs:
        ids_by_kind.setdefault(kind, []).append(ref_id)
    selects: list[sa.Select] = []
    for kind, ids in ids_by_kind.items():
        try:
            info = get_kind(AssetKind(kind))
        except (KeyError, ValueError):
            continue
        if info.is_project_scoped:
            selects.extend(
                select.where(sa.column("id").in_(ids)) for select in _kind_selects(info, project_id)
            )
    if not selects:
        return []
    unioned = sa.union_all(*selects).subquery("visible_assets")
    rows = [dict(row) for row in session.execute(sa.select(unioned)).mappings().all()]
    entity_ids = [row["id"] for row in rows if row["kind"] == AssetKind.ENTITY.value]
    if not entity_ids:
        return rows
    hidden = active_revision_member_ids(session, project_id=project_id, entity_ids=entity_ids)
    return [row for row in rows if row["kind"] != AssetKind.ENTITY.value or row["id"] not in hidden]


def apply_workspace_staleness(
    session: Session,
    project_id: uuid.UUID,
    rows: list[dict],
    *,
    tenant_id: Optional[uuid.UUID],
) -> None:
    """Stamp ``last_materialized_at``, lineage staleness, and the step an
    ``upstream_pending`` row waits on.

    The staleness read already fetches every row's latest materialization,
    so ``last_materialized_at`` comes from it rather than a second query.
    The waited-on step is named only when it passes
    :func:`load_visible_project_asset_rows`; otherwise the row still reports
    ``upstream_pending`` without a name, so the badge never leaks an asset
    from outside the listing.
    """
    from backend.modules.lineage.staleness import compute_staleness_verdicts

    verdicts = compute_staleness_verdicts(
        session, [(row["kind"], row["id"]) for row in rows], tenant_id=tenant_id
    )
    pending_on = {verdict.pending_on for verdict in verdicts.values() if verdict.pending_on}
    labels = {
        (row["kind"], row["id"]): AssetRefLabel(kind=row["kind"], id=row["id"], name=row["name"])
        for row in (
            load_visible_project_asset_rows(session, project_id, pending_on) if pending_on else []
        )
    }
    for row in rows:
        verdict = verdicts.get((row["kind"], row["id"]))
        if verdict is None:
            continue
        row["last_materialized_at"] = verdict.materialized_at
        row["staleness"] = verdict.status.value
        row["staleness_pending_on"] = labels.get(verdict.pending_on) if verdict.pending_on else None


def _load_thumbnail_hints(
    session: Session,
    refs: list[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], AssetThumbnailHint]:
    """Batch-load the cheap kind-specific extras the frontend needs to
    draw a real, data-backed thumbnail.

    Each supported kind gets one batched query for the current page:
    document text/mime, document workspace format, datatable columns,
    transform source and network
    source-type. Missing data is an honest "no real preview available"
    state on the frontend, not a generated screenshot facsimile.
    """
    out: dict[tuple[str, uuid.UUID], AssetThumbnailHint] = {}
    if not refs:
        return out

    def _merge(kind: AssetKind, rid: uuid.UUID, **values: object) -> None:
        key = (kind.value, rid)
        current = out.get(key) or AssetThumbnailHint()
        data = current.model_dump()
        for field, value in values.items():
            if value is not None:
                data[field] = value
        out[key] = AssetThumbnailHint.model_validate(data)

    doc_ids = [rid for (kind, rid) in refs if kind == AssetKind.DOCUMENT.value]
    if doc_ids:
        from sqlmodel import col

        from backend.models.documents.documents import DocumentChunk

        ranked_chunks = (
            sa.select(
                col(DocumentChunk.document_id).label("document_id"),
                col(DocumentChunk.content).label("content"),
                sa.func.row_number()
                .over(
                    partition_by=col(DocumentChunk.document_id),
                    order_by=col(DocumentChunk.chunk_index),
                )
                .label("rn"),
            )
            .where(col(DocumentChunk.document_id).in_(doc_ids))
            .subquery("first_document_chunks")
        )
        rows = session.execute(
            sa.select(ranked_chunks.c.document_id, ranked_chunks.c.content).where(
                ranked_chunks.c.rn == 1
            )
        ).all()
        for row in rows:
            _merge(
                AssetKind.DOCUMENT,
                row.document_id,
                preview_text=_preview_text(row.content),
            )

        from backend.models.documents.documents import Document

        doc_rows = session.execute(
            sa.select(
                col(Document.id),
                col(Document.mime_type),
                col(Document.processing_status),
            ).where(col(Document.id).in_(doc_ids))
        ).all()
        for row in doc_rows:
            _merge(
                AssetKind.DOCUMENT,
                row.id,
                mime_type=row.mime_type,
                processing_status=row.processing_status,
            )

    doc_ws_ids = [rid for (kind, rid) in refs if kind == AssetKind.DOCUMENT_WORKSPACE.value]
    if doc_ws_ids:
        from sqlmodel import col

        from backend.models.documents.workspaces import DocumentWorkspace

        rows = session.execute(
            sa.select(
                col(DocumentWorkspace.id),
                col(DocumentWorkspace.content_format),
                col(DocumentWorkspace.format),
            ).where(col(DocumentWorkspace.id).in_(doc_ws_ids))
        ).all()
        for row in rows:
            _merge(
                AssetKind.DOCUMENT_WORKSPACE,
                row.id,
                content_format=row.format or row.content_format,
            )

    table_ids = [rid for (kind, rid) in refs if kind == AssetKind.DATATABLE.value]
    if table_ids:
        from sqlmodel import col

        from backend.models.tables.data_tables import DataTable

        rows = session.execute(
            sa.select(col(DataTable.id), col(DataTable.columns)).where(
                col(DataTable.id).in_(table_ids)
            )
        ).all()
        for row in rows:
            columns = _column_names(row.columns)
            if columns:
                _merge(
                    AssetKind.DATATABLE,
                    row.id,
                    columns=columns,
                )

    transform_ids = [rid for (kind, rid) in refs if kind == AssetKind.TRANSFORM.value]
    if transform_ids:
        from sqlmodel import col

        from backend.models.transforms import Transform

        rows = session.execute(
            sa.select(col(Transform.id), col(Transform.kind), col(Transform.source_code)).where(
                col(Transform.id).in_(transform_ids)
            )
        ).all()
        for row in rows:
            _merge(
                AssetKind.TRANSFORM,
                row.id,
                content_format=row.kind,
                source_code=_preview_text(row.source_code, limit=900),
            )

    net_ids = [rid for (kind, rid) in refs if kind == AssetKind.NETWORK_WORKSPACE.value]
    if net_ids:
        from sqlmodel import col

        from backend.models.workspaces.network import NetworkWorkspace

        rows = session.execute(
            sa.select(col(NetworkWorkspace.id), col(NetworkWorkspace.source_type)).where(
                col(NetworkWorkspace.id).in_(net_ids)
            )
        ).all()
        for row in rows:
            _merge(AssetKind.NETWORK_WORKSPACE, row.id, source_type=row.source_type)

    return out


def _preview_text(value: str | None, *, limit: int = 500) -> str | None:
    if not value:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    return text[:limit]


def _column_names(columns: object, *, limit: int = 8) -> list[str]:
    if not isinstance(columns, list):
        return []
    names: list[str] = []
    for column in columns:
        name: object
        if isinstance(column, dict):
            name = column.get("name") or column.get("id") or ""
        else:
            name = str(column)
        text = str(name).strip()
        if text and text not in names:
            names.append(text)
        if len(names) >= limit:
            break
    return names


def load_tag_map(
    session: Session,
    project_id: uuid.UUID,
    refs: list[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], list[AssetTagView]]:
    """Load tags for the given asset refs in one round-trip.

    Returns ``{(kind, id): [tag, ...]}``. Labels within each entry are
    sorted for a stable response shape. An entity also carries the labels of
    the duplicates merged into it, each label once.
    """
    if not refs:
        return {}
    from sqlmodel import col

    from backend.models.assets.tags import AssetTag

    members = _foldable_members(session, refs)
    lookup = _with_members(refs, members)
    stmt = (
        sa.select(
            col(AssetTag.asset_kind),
            col(AssetTag.asset_id),
            col(AssetTag.label),
            col(AssetTag.color),
        )
        .where(col(AssetTag.project_id) == project_id)
        .where(sa.tuple_(col(AssetTag.asset_kind), col(AssetTag.asset_id)).in_(lookup))
        .order_by(col(AssetTag.label).asc())
    )
    stored: dict[tuple[str, uuid.UUID], list[AssetTagView]] = {}
    for row in session.execute(stmt).all():
        key = (row.asset_kind, row.asset_id)
        stored.setdefault(key, []).append(AssetTagView(label=row.label, color=row.color))
    out: dict[tuple[str, uuid.UUID], list[AssetTagView]] = {}
    for ref in refs:
        merged: dict[str, AssetTagView] = {}
        for stored_ref in _answering_refs(ref, members):
            for tag in stored.get(stored_ref, []):
                merged.setdefault(tag.label, tag)
        if merged:
            out[ref] = sorted(merged.values(), key=lambda tag: tag.label)
    return out


def load_note_map(
    session: Session,
    project_id: uuid.UUID,
    refs: list[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], str]:
    """Load the full note body for the given asset refs in one round-trip.

    A branch reads Main's note beside its own; its own is the one it sees.
    An entity without a note of its own shows the note of a duplicate merged
    into it. Blank notes are left out.
    """
    if not refs:
        return {}
    from sqlmodel import col

    from backend.models.assets.notes import AssetNote
    from backend.modules.assets.annotation_overlay import own_first

    members = _foldable_members(session, refs)
    rows = session.scalars(
        sa.select(AssetNote)
        .where(col(AssetNote.project_id) == project_id)
        .where(
            sa.tuple_(col(AssetNote.asset_kind), col(AssetNote.asset_id)).in_(
                _with_members(refs, members)
            )
        )
    ).all()
    notes = own_first(rows, key=lambda note: (note.asset_kind, note.asset_id))
    body_of = {(note.asset_kind, note.asset_id): note.body for note in notes if note.body.strip()}
    out: dict[tuple[str, uuid.UUID], str] = {}
    for ref in refs:
        body = next(
            (
                body_of[stored_ref]
                for stored_ref in _answering_refs(ref, members)
                if stored_ref in body_of
            ),
            None,
        )
        if body is not None:
            out[ref] = body
    return out


def _foldable_members(
    session: Session, refs: list[tuple[str, uuid.UUID]]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """The duplicates each entity in ``refs`` shows attachments for, in one lookup."""
    # Imported here: the ontology package imports assets while it loads.
    from backend.modules.ontology.entity_survivors import foldable_members_of

    return foldable_members_of(
        session,
        canonical_ids=[asset_id for kind, asset_id in refs if kind == AssetKind.ENTITY.value],
    )


def _with_members(
    refs: list[tuple[str, uuid.UUID]], members: dict[uuid.UUID, list[uuid.UUID]]
) -> list[tuple[str, uuid.UUID]]:
    """``refs`` plus the refs of the duplicates that fold into them."""
    return list(
        dict.fromkeys(
            [
                *refs,
                *((AssetKind.ENTITY.value, member) for ids in members.values() for member in ids),
            ]
        )
    )


def _answering_refs(
    ref: tuple[str, uuid.UUID], members: dict[uuid.UUID, list[uuid.UUID]]
) -> list[tuple[str, uuid.UUID]]:
    """The ref itself, then the refs of the duplicates that fold into it."""
    kind, asset_id = ref
    if kind != AssetKind.ENTITY.value:
        return [ref]
    return [ref, *((kind, member) for member in members.get(asset_id, []))]


def load_screenshot_map(
    session: Session,
    refs: list[tuple[str, uuid.UUID]],
    *,
    project_id: uuid.UUID,
) -> dict[tuple[str, uuid.UUID], tuple[str, datetime]]:
    """Captured-screenshot URLs for the current page, one batched query.

    Returns ``(url, captured_at)`` keyed by the listing ref. The URL
    carries the capture timestamp as a cache-buster so a fresh capture
    is never hidden behind the browser cache of the old one.

    Workspace rows on a branch use copy-on-write: an untouched workspace is
    still the Main row, while a changed workspace has a branch-owned row with
    a new id. Thumbnail rows are exact-scoped because captures belong to one
    workspace row, so an ordinary branch-scoped query hides the Main capture
    for every inherited workspace. This lookup is intentionally cross-branch,
    bounded to the current project and the already-visible workspace ids; the
    ids select the correct capture, and branch-owned copies naturally win
    because they have their own ids.
    """

    from backend.models.workspaces.thumbnails import (
        CAPTURE_KIND_BY_RESOURCE_KIND,
        WorkspaceThumbnail,
    )

    wanted = [(kind, rid) for (kind, rid) in refs if kind in CAPTURE_KIND_BY_RESOURCE_KIND]
    if not wanted:
        return {}
    ids = [rid for (_kind, rid) in wanted]
    rows = session.execute(
        sa.select(
            col(WorkspaceThumbnail.workspace_kind),
            col(WorkspaceThumbnail.workspace_id),
            col(WorkspaceThumbnail.captured_at),
        )
        .where(col(WorkspaceThumbnail.workspace_id).in_(ids))
        .where(col(WorkspaceThumbnail.project_id) == project_id)
        .execution_options(include_all_project_branches=True)
    ).all()
    by_target = {(row[0], row[1]): row[2] for row in rows}
    out: dict[tuple[str, uuid.UUID], tuple[str, datetime]] = {}
    for kind, rid in wanted:
        workspace_kind = CAPTURE_KIND_BY_RESOURCE_KIND[kind]
        captured_at = by_target.get((workspace_kind, rid))
        if captured_at is None:
            continue
        out[(kind, rid)] = (
            f"/api/workspace-thumbnails/{workspace_kind}/{rid}?v={int(captured_at.timestamp())}",
            captured_at,
        )
    return out
