"""Project-scoped direct asset inputs for SQL and Python transforms."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.security.sql_safety import is_valid_data_table_name
from backend.models.documents.documents import Document
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind

if TYPE_CHECKING:
    from backend.core.transforms.input_resolution import ResolvedTransformInput


def resolve_direct_input(
    session: Session,
    transform: Transform,
    entry: dict[str, Any],
    *,
    name: str | None,
) -> ResolvedTransformInput:
    from backend.core.transforms.input_resolution import (
        _MSG_INPUT_BAD_PG_NAME,
        _MSG_INPUT_CROSS_PROJECT,
        _MSG_INPUT_MISSING_NAME,
        _MSG_INPUT_NOT_FOUND,
        ResolvedInputAsset,
        ResolvedTransformInput,
        TransformInputResolutionError,
        _asset_in_project,
        _document_input_assets,
        _documents_dataframe,
    )

    try:
        kind = AssetKind(str(entry.get("kind")))
    except ValueError as exc:
        raise TransformInputResolutionError(_MSG_INPUT_NOT_FOUND) from exc
    raw_id = entry.get("id")
    try:
        input_id = uuid.UUID(str(raw_id))
    except (TypeError, ValueError) as exc:
        raise TransformInputResolutionError(_MSG_INPUT_NOT_FOUND) from exc

    if kind == AssetKind.DATATABLE:
        dt = visible_scoped_row_or_none(session, DataTable, input_id)
        if dt is None:
            raise TransformInputResolutionError(_MSG_INPUT_NOT_FOUND)
        if dt.project_id != transform.project_id:
            raise TransformInputResolutionError(_MSG_INPUT_CROSS_PROJECT)
        if not is_valid_data_table_name(dt.pg_table_name):
            raise TransformInputResolutionError(_MSG_INPUT_BAD_PG_NAME)
        return ResolvedTransformInput(
            name=name or dt.pg_table_name,
            kind=kind,
            datatable=dt,
            input_assets=[ResolvedInputAsset(kind=kind, id=dt.id)],
            source_entry=entry,
        )

    if kind == AssetKind.DOCUMENT:
        doc = session.get(Document, input_id)
        if doc is None or doc.project_id != transform.project_id:
            raise TransformInputResolutionError(_MSG_INPUT_NOT_FOUND)
        if name is None:
            raise TransformInputResolutionError(_MSG_INPUT_MISSING_NAME)
        return ResolvedTransformInput(
            name=name,
            kind=kind,
            dataframe=_documents_dataframe(session, [doc]),
            input_assets=_document_input_assets(
                session,
                transform.project_id,
                [doc],
                source="transform_input",
            ),
            source_entry=entry,
        )

    if not _asset_in_project(session, kind, input_id, transform.project_id):
        raise TransformInputResolutionError(_MSG_INPUT_NOT_FOUND)
    raise TransformInputResolutionError(
        f"direct transform input kind={kind.value!r} is valid for lineage "
        "but has no runtime DataFrame"
    )
