"""Independent artifact-coverage measurement for agent-task deliverables.

Why this exists: self-certification is not a sufficient completion check. Two
runs of the same scheduled task with the same detailed goal produced a
6,286-paragraph full-coverage report (run bee73f9d) and an 87-paragraph
placeholder report whose agent marked its goal complete while every plan step
sat pending (run 303f720e). The goal gate catches an agent that honestly
reports stopping early; it cannot catch one that wrongly certifies completion.
This gate ignores the agent's own report entirely: it re-opens the delivered
DOCX bytes, measures their structure with python-docx, and compares that
against the rows the session actually exported via ``stage_query`` (recorded
tool-side in the session's ``data_provenance.json``).

The rule
--------
When the session's total exported rows reach
``COVERAGE_GATE_MIN_EXPORTED_ROWS`` and the delivered DOCX content units
(table rows + non-empty paragraphs) fall below
``COVERAGE_GATE_MIN_CONTENT_RATIO`` of that total, the node fails with a
message naming both numbers, the per-export breakdown, and what a rerun must
do differently. Below the row floor the gate stays silent: small reports are
legitimate, and an aggregate summary over a small export is structurally
indistinguishable from a thin placeholder.

Content units count table rows *and* non-empty paragraphs because legitimate
full-coverage reports take both shapes: run bee73f9d covered its rows as one
appendix subsection (paragraph) per row, so a table-row-only measure would
fail exactly the run this gate must pass. Empty paragraphs are spacing, not
content, and are not counted; table rows count regardless of cell text since
cell emptiness is a content-quality question this structural floor does not
judge. The 10% floor is deliberately permissive — it is a fabrication tripwire
(303f720e measured ~1.4% of its export), not proof of full coverage; the goal
gate and the agent's own measurement passes remain responsible for the rest.

Boundaries (documented, by design)
----------------------------------
- Only File-asset deliverables are measured: they are the only deliverable
  kind carrying agent-produced original bytes (``run_python`` deliver_file /
  artifact materialization). Document workspaces materialize text and
  Document rows are ingestion artifacts; neither has DOCX bytes to re-open.
- Only ``.docx`` files are measured. Other file kinds (xlsx, csv, pdf, ...)
  have no python-docx-measurable structure and are skipped; a session whose
  only deliverables are non-DOCX passes this gate untouched.
- Measurements aggregate across all delivered DOCX files, since coverage may
  legitimately be split across volumes (report + appendix).
- Body-level paragraphs and tables are counted (nested tables are not); the
  measure is a floor, and python-docx-built documents — the sandbox's
  approved library — keep their content at body level.
"""

from __future__ import annotations

import io
import math
import uuid
from base64 import b64decode
from binascii import Error as Base64Error
from typing import Any
from zipfile import BadZipFile

from docx import Document as DocxDocument
from docx.document import Document as DocumentObject
from docx.opc.exceptions import PackageNotFoundError
from sqlmodel import Session

from backend.core.agent.run_python.provenance_records import load_stage_query_exports
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.object_storage import ObjectStorageError, get_object_storage

#: Total exported rows below which the gate stays silent. Small exports
#: legitimately produce small reports; only large exports make a thin
#: artifact a reliable fabrication signal.
COVERAGE_GATE_MIN_EXPORTED_ROWS = 500

#: Minimum delivered content units (table rows + non-empty paragraphs) as a
#: fraction of total exported rows. The node fails when measured units fall
#: strictly below this share of the export.
COVERAGE_GATE_MIN_CONTENT_RATIO = 0.10

_DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def delivered_docx_artifacts(
    session: Session,
    *,
    project: Project,
    generated_assets: list[dict[str, Any]],
) -> list[tuple[str, bytes]]:
    """Resolve a run's generated assets to the delivered DOCX byte payloads.

    Shared loading machinery for every gate that re-opens delivered bytes
    (coverage measurement, acceptance criteria): returns ``(filename, bytes)``
    for each File-kind DOCX deliverable, handling both run modes — archived
    inline ``content_base64`` payloads from test runs and object-storage blobs
    from live runs. Non-file kinds and non-DOCX files are skipped (the
    documented gate boundary); unreadable payloads raise.
    """
    artifacts: list[tuple[str, bytes]] = []
    for asset in generated_assets:
        delivered = _delivered_docx(session, project=project, asset=asset)
        if delivered is not None:
            artifacts.append(delivered)
    return artifacts


def open_delivered_docx(filename: str, content: bytes) -> DocumentObject:
    """Open delivered DOCX bytes, failing the node explicitly when corrupt.

    The sandbox builds DOCX with python-docx, so a delivered .docx that
    python-docx cannot re-open is a corrupt deliverable, and silently
    skipping it would let exactly the runs the gates exist for pass
    unmeasured.
    """
    try:
        return DocxDocument(io.BytesIO(content))
    except (PackageNotFoundError, BadZipFile, KeyError, ValueError) as exc:
        raise ManagedPipelineValidationError(
            f"delivered file {filename!r} could not be opened as DOCX for "
            f"independent measurement: {exc}; a rerun must deliver "
            "a valid .docx artifact"
        ) from exc


def validate_artifact_coverage(
    session: Session,
    *,
    project: Project,
    conversation_id: uuid.UUID,
    generated_assets: list[dict[str, Any]],
    artifacts: list[tuple[str, bytes]] | None = None,
) -> None:
    """Fail the node when delivered DOCX structure cannot cover the export.

    Runs after the goal gate and the deliverable-presence check, so this
    message only ever fires for a run that delivered *something* and whose
    agent certified completion — exactly the failure mode where independent
    measurement is the last line of defense.

    ``artifacts`` lets the gate pipeline fetch the delivered blobs once and
    share them across gates; ``None`` fetches here.
    """
    exports = load_stage_query_exports(conversation_id)
    total_exported = sum(export["row_count"] for export in exports)
    if total_exported < COVERAGE_GATE_MIN_EXPORTED_ROWS:
        return
    if artifacts is None:
        artifacts = delivered_docx_artifacts(
            session, project=project, generated_assets=generated_assets
        )
    measurements = [
        _measure_docx(filename, content) for filename, content in artifacts
    ]
    if not measurements:
        return
    paragraphs = sum(item["paragraphs"] for item in measurements)
    table_rows = sum(item["table_rows"] for item in measurements)
    # ceil keeps the threshold exact for the strict "< ratio" rule on
    # non-integer products: 6286 rows -> 628.6 -> fail at 628, pass at 629.
    required_units = math.ceil(total_exported * COVERAGE_GATE_MIN_CONTENT_RATIO)
    if paragraphs + table_rows >= required_units:
        return
    raise ManagedPipelineValidationError(
        _coverage_failure_message(
            total_exported=total_exported,
            required_units=required_units,
            paragraphs=paragraphs,
            table_rows=table_rows,
            measurements=measurements,
            exports=exports,
        )
    )


def _coverage_failure_message(
    *,
    total_exported: int,
    required_units: int,
    paragraphs: int,
    table_rows: int,
    measurements: list[dict[str, Any]],
    exports: list[dict[str, Any]],
) -> str:
    artifact_names = ", ".join(item["filename"] for item in measurements)
    breakdown = "; ".join(
        f"{export['staged_path']}={export['row_count']} rows" for export in exports
    )
    ratio_label = f"{COVERAGE_GATE_MIN_CONTENT_RATIO:.0%}"
    return (
        "delivered artifact does not cover the exported data: the session "
        f"exported {total_exported} rows via stage_query, but the delivered "
        f"DOCX ({artifact_names}) contains only {paragraphs} paragraphs and "
        f"{table_rows} table rows — {paragraphs + table_rows} content units, "
        f"below the coverage floor of {required_units} ({ratio_label} of "
        f"exported rows). Export breakdown: {breakdown}. A rerun must not "
        "stop at a summary or placeholder pass: rebuild the deliverable so "
        "it covers every exported row (or the goal's stated coverage "
        "criteria), assembling it incrementally and re-measuring the "
        "document's paragraph and table-row counts against the exported row "
        "totals before marking the goal complete."
    )


def _delivered_docx(
    session: Session,
    *,
    project: Project,
    asset: dict[str, Any],
) -> tuple[str, bytes] | None:
    """Resolve a generated asset to ``(filename, bytes)`` when it is a DOCX file.

    Handles both run modes: test runs carry the archived blob inline as
    ``content_base64`` (the File row is archived and ``asset_id`` cleared),
    while live runs reference a File asset whose bytes live in object
    storage. Non-file kinds and non-DOCX files return ``None`` — the
    documented gate boundary.
    """
    if asset.get("asset_kind") != AssetKind.FILE.value:
        return None
    content_base64 = asset.get("content_base64")
    if isinstance(content_base64, str) and content_base64:
        filename = str(asset.get("filename") or asset.get("display_name") or "")
        if not _looks_like_docx(filename, asset.get("content_type")):
            return None
        try:
            return filename or "delivered.docx", b64decode(content_base64, validate=True)
        except (Base64Error, ValueError) as exc:
            raise ManagedPipelineValidationError(
                f"delivered file {filename!r} carried an unreadable archived "
                f"payload, so independent coverage measurement is impossible: {exc}"
            ) from exc
    file_asset = _file_asset_row(session, project=project, asset=asset)
    if file_asset is None:
        return None
    if not _looks_like_docx(file_asset.filename, file_asset.content_type):
        return None
    try:
        content = get_object_storage().get(file_asset.blob_key)
    except ObjectStorageError as exc:
        raise ManagedPipelineValidationError(
            f"delivered file {file_asset.filename!r} could not be read back "
            f"from object storage for independent coverage measurement: {exc}"
        ) from exc
    return file_asset.filename or "delivered.docx", content


def _file_asset_row(
    session: Session,
    *,
    project: Project,
    asset: dict[str, Any],
) -> FileAsset | None:
    raw_id = asset.get("asset_id") or asset.get("source_asset_id")
    try:
        asset_id = uuid.UUID(str(raw_id))
    except (TypeError, ValueError):
        return None
    file_asset = session.get(FileAsset, asset_id)
    if file_asset is None or file_asset.project_id != project.id:
        return None
    return file_asset


def _looks_like_docx(filename: str | None, content_type: Any) -> bool:
    if filename and filename.lower().endswith(".docx"):
        return True
    declared = str(content_type or "").split(";", 1)[0].strip().lower()
    return declared == _DOCX_CONTENT_TYPE


def _measure_docx(filename: str, content: bytes) -> dict[str, Any]:
    """Count body paragraphs (non-empty), tables, and table rows in one DOCX."""
    document = open_delivered_docx(filename, content)
    paragraphs = sum(1 for paragraph in document.paragraphs if paragraph.text.strip())
    tables = list(document.tables)
    return {
        "filename": filename,
        "paragraphs": paragraphs,
        "tables": len(tables),
        "table_rows": sum(len(table.rows) for table in tables),
    }


__all__ = [
    "COVERAGE_GATE_MIN_CONTENT_RATIO",
    "COVERAGE_GATE_MIN_EXPORTED_ROWS",
    "delivered_docx_artifacts",
    "open_delivered_docx",
    "validate_artifact_coverage",
]
