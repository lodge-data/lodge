"""Admit content a person takes out of Lodge under the ``export`` operation.

Every route that hands over complete content (original bytes, rendered exports,
bundles, table files) calls one of these after its ordinary governed read has
found the target. The read path already answers "missing or invisible" with a
404; these gates answer "visible but not exportable" with a 403 whose body names
no restricted value.

A complete disclosure (``properties=None``) requires export access to every
field of the target. A table export may instead name an explicit column
selection, which is admitted exactly; denied columns are never dropped silently.

Viewing is a read, downloading is an export. A byte route serves a safe media
type ``inline`` on read access alone; every ``attachment`` response is built by
:func:`attachment_headers`, which takes an :class:`ExportReceipt` that only the
admission functions here can mint. A route therefore cannot hand over a
download without passing export admission.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import quote

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_document_payload_evidence,
    admitted_tuple_evidence,
    denied_operations,
)

if TYPE_CHECKING:
    from backend.core.auth.base import AuthUser
    from backend.core.tables.access.selected_stream import TableSelection
    from backend.models.tables.data_tables import DataTable

EXPORT_REFUSED = "This content cannot be exported"
COLUMNS_REFUSED = (
    "Some columns of this table cannot be exported. Select the columns to export explicitly."
)
COLUMNS_UNAVAILABLE = "Selected columns are unavailable"
CLASSIFICATION_PENDING = "Access classification is still applying. Retry shortly."

_DENIED = "42501"
# Bounds each probe's id array; one probe per batch, never per row.
_PROBE_BATCH = 5000
_PENDING = "55000"


_RECEIPT_KEY = object()


@dataclass(frozen=True)
class ExportReceipt:
    """Proof that export admission passed for the content about to be sent.

    Minted only by this module's admission functions; constructing one
    elsewhere raises, so an attachment cannot be produced without admission.
    """

    evidence: frozenset[uuid.UUID]
    _key: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._key is not _RECEIPT_KEY:
            raise TypeError("Export receipts come only from export admission")


def _receipt(evidence: frozenset[uuid.UUID] = frozenset()) -> ExportReceipt:
    """The one place an export is admitted, so viewing as someone is refused here."""
    _refuse_while_viewing_as()
    return ExportReceipt(evidence, _RECEIPT_KEY)


# Types a browser may render in-page from Lodge's origin. SVG, HTML and XML
# can run script or load content and are never served inline.
_INLINE_PREFIXES = ("image/", "video/", "audio/")
_INLINE_EXACT = frozenset({"application/pdf", "text/plain", "text/csv", "application/json"})
_NEVER_INLINE = frozenset({"image/svg+xml"})


def inline_viewable(media_type: str | None) -> bool:
    """Whether bytes of this type may be shown in Lodge on read access alone."""
    base = (media_type or "").split(";", 1)[0].strip().lower()
    if not base or base in _NEVER_INLINE:
        return False
    return base in _INLINE_EXACT or base.startswith(_INLINE_PREFIXES)


def _filename_parameters(filename: str) -> str:
    fallback = (
        "".join(char if char.isalnum() or char in {"-", "_", "."} else "_" for char in filename)[
            :128
        ]
        or "download.bin"
    )
    return f"filename=\"{fallback}\"; filename*=UTF-8''{quote(filename)}"


def inline_headers(media_type: str, filename: str) -> dict[str, str]:
    """Headers for viewing in Lodge; refuses a type that is not inline-viewable."""
    if not inline_viewable(media_type):
        raise ValueError("This media type is only available as a download")
    headers = {
        "Content-Disposition": "inline; " + _filename_parameters(filename),
        "X-Content-Type-Options": "nosniff",
    }
    if not media_type.lower().startswith("application/pdf"):
        # No script or same-origin powers for an opened image or text file.
        # PDFs are excluded: a sandboxed context disables the PDF viewer.
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return headers


def attachment_headers(receipt: ExportReceipt, filename: str) -> dict[str, str]:
    """Headers for a download, which only an admitted export may carry."""
    if not isinstance(receipt, ExportReceipt):
        raise TypeError("A download requires export admission")
    return {
        "Content-Disposition": "attachment; " + _filename_parameters(filename),
        "X-Content-Type-Options": "nosniff",
    }


def _sqlstate(exc: DBAPIError) -> str | None:
    original = exc.orig
    return getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)


def _refused(detail: str = EXPORT_REFUSED) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


@contextmanager
def _target_tenant(session: Session, project_id: uuid.UUID) -> Iterator[None]:
    """Evaluate a tenantless request (a system administrator) in the target's tenant.

    The probes compare the stamped tenant with the target's. A request that
    already has a tenant keeps it, so it can never probe another tenant.
    """
    if get_tenant_id() is not None:
        yield
        return
    from backend.models.projects.projects import Project

    tenant = session.scalar(select(col(Project.tenant_id)).where(col(Project.id) == project_id))
    with tenant_scope(tenant):
        yield


def _refuse_while_viewing_as() -> None:
    """Viewing as someone never exports: the administrator sees, nothing leaves."""
    from backend.core.middleware.view_as_context import active_view_as, read_only_detail

    view = active_view_as()
    if view is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=read_only_detail(view, "export data")
        )


def require_export(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    *,
    properties: Collection[str] | None = None,
) -> ExportReceipt:
    """Admit exporting one visible target, completely or for selected fields."""
    try:
        with _target_tenant(session, project_id), session.begin_nested():
            return _receipt(
                admitted_tuple_evidence(
                    session, project_id, kind, asset_id, "export", properties=properties
                )
            )
    except DBAPIError as exc:
        if _sqlstate(exc) == _DENIED:
            raise _refused() from None
        raise


def require_document_export(
    session: Session, project_id: uuid.UUID, document_id: uuid.UUID
) -> ExportReceipt:
    """Admit a document's complete original, which carries every chunk and element."""
    try:
        with _target_tenant(session, project_id), session.begin_nested():
            return _receipt(
                admitted_document_payload_evidence(session, project_id, document_id, "export")
            )
    except DBAPIError as exc:
        if _sqlstate(exc) == _DENIED:
            raise _refused() from None
        raise


def personal_document_receipt(project_id: uuid.UUID | None) -> ExportReceipt:
    """A personal document (no project) carries no project rules to restrict export."""
    if project_id is not None:
        raise ValueError("A project document must pass export admission")
    return _receipt()


def require_document_read(session: Session, project_id: uuid.UUID, document_id: uuid.UUID) -> None:
    """Admit viewing a document's original bytes, which carry every chunk and element.

    Viewing needs no export, but the original still discloses children an
    ordinary read may hide, so every one must be readable.
    """
    try:
        with _target_tenant(session, project_id), session.begin_nested():
            admitted_document_payload_evidence(session, project_id, document_id, "read")
    except DBAPIError as exc:
        if _sqlstate(exc) == _DENIED:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The complete original is not available",
            ) from None
        raise


def export_denials(
    session: Session, project_id: uuid.UUID, kind: AssetKind, target_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, frozenset[str]]:
    """One batched probe: targets with any export denial, and the denied fields.

    The empty field name means the whole target. Callers disclosing complete
    records treat any entry as a refusal for that record.
    """
    unique = list(dict.fromkeys(target_ids))
    denied: dict[uuid.UUID, frozenset[str]] = {}
    with _target_tenant(session, project_id):
        for start in range(0, len(unique), _PROBE_BATCH):
            denied.update(
                denied_operations(
                    session, project_id, kind, unique[start : start + _PROBE_BATCH], "export"
                )
            )
    return denied


def require_complete_batch_export(
    session: Session, project_id: uuid.UUID, kind: AssetKind, target_ids: Sequence[uuid.UUID]
) -> ExportReceipt:
    """Refuse a multi-record disclosure when any included record is not exportable."""
    if export_denials(session, project_id, kind, target_ids):
        raise _refused()
    return _receipt()


@dataclass(frozen=True)
class TableDisclosure:
    """Admitted rows to stream; ``receipt`` is set only for an export."""

    selection: TableSelection
    receipt: ExportReceipt | None


@contextmanager
def open_table_disclosure(
    session: Session,
    table: DataTable,
    user: AuthUser,
    *,
    export: bool,
    columns: Sequence[str] | None = None,
    limit: int | None = None,
) -> Iterator[TableDisclosure]:
    """Stream exactly the rows and columns this viewer may view or export.

    For an export, ``columns=None`` exports every column the viewer can read
    and is refused when any of them carries an export restriction. An explicit
    selection is admitted as named. Rows whose requirement for the operation the
    viewer lacks are not part of the population, as hidden rows are not part
    of a read.
    """
    from backend.core.tables.access.destination_rows import TableDestinationUnavailable
    from backend.core.tables.access.governor import ReadGovernor
    from backend.core.tables.access.selected_stream import open_governed_table_selection
    from backend.core.tables.ingestion.column_schema import is_internal_column

    if columns is not None:
        selected = list(columns)
        if not selected or len(set(selected)) != len(selected):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Select each column once",
            )
        declared = {str(column["name"]) for column in table.columns or []}
        # A hidden column and a missing one get the same answer.
        if (
            any(is_internal_column(name) or name not in declared for name in selected)
            or ReadGovernor.for_table(session, table).visible_columns(selected) != selected
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=COLUMNS_UNAVAILABLE
            )
    try:
        if export:
            with session.begin_nested():
                denied = export_denials(session, table.project_id, AssetKind.DATATABLE, [table.id])
            if "" in denied.get(table.id, frozenset()):
                raise _refused()
        with open_governed_table_selection(
            session,
            table,
            user,
            columns=columns,
            operation="export" if export else "read",
            limit=limit,
        ) as selection:
            yield TableDisclosure(selection, _receipt() if export else None)
    except TableDestinationUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=CLASSIFICATION_PENDING
        ) from exc
    except DBAPIError as exc:
        code = _sqlstate(exc)
        if code == _PENDING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=CLASSIFICATION_PENDING
            ) from None
        if code == _DENIED:
            raise _refused(COLUMNS_REFUSED if columns is None else EXPORT_REFUSED) from None
        raise
    except PermissionError as exc:
        # Admission refused the viewer, the columns changed under the request,
        # or stored data failed authentication: never a partial export.
        raise _refused() from exc


@contextmanager
def open_table_export(
    session: Session,
    table: DataTable,
    user: AuthUser,
    *,
    columns: Sequence[str] | None = None,
    limit: int | None = None,
) -> Iterator[TableSelection]:
    """Export selection; see :func:`open_table_disclosure`."""
    with open_table_disclosure(
        session, table, user, export=True, columns=columns, limit=limit
    ) as disclosure:
        yield disclosure.selection


def require_source_export(
    session: Session, project_id: uuid.UUID, kind: AssetKind, asset_id: uuid.UUID
) -> None:
    """Admit exporting a publication source; a document exports its complete original."""
    if kind == AssetKind.DOCUMENT:
        require_document_export(session, project_id, asset_id)
    else:
        require_export(session, project_id, kind, asset_id)


__all__ = [
    "require_source_export",
    "CLASSIFICATION_PENDING",
    "COLUMNS_REFUSED",
    "COLUMNS_UNAVAILABLE",
    "EXPORT_REFUSED",
    "ExportReceipt",
    "TableDisclosure",
    "attachment_headers",
    "export_denials",
    "inline_headers",
    "inline_viewable",
    "open_table_disclosure",
    "open_table_export",
    "personal_document_receipt",
    "require_complete_batch_export",
    "require_document_export",
    "require_document_read",
    "require_export",
]
