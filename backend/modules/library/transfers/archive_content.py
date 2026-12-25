"""Export complete admitted content with explicit credential-safe formats."""

from __future__ import annotations

import io
import uuid
import zipfile
from collections.abc import Callable, Iterator
from copy import deepcopy
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.models.documents.documents import DocumentChunk, DocumentElement
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.modules.assets import AssetKind
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import (
    ARCHIVE_READER_KINDS,
    assert_transfer_format,
    evidence,
    source_or_404,
    spreadsheet_binding,
)
from backend.modules.library.transfers.archive_datatable import export_datatable
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.blob_stream import CHUNK_BYTES, ObjectReadStream
from backend.modules.library.transfers.configuration import FIELDS, configuration
from backend.modules.library.transfers.control import PlannedEntry
from backend.modules.library.transfers.document_package import AttachmentLinks
from backend.modules.library.transfers.plan import archive_segment
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_document_payload_evidence,
)


def fields(row: Any, names: tuple[str, ...]) -> dict[str, Any]:
    return {name: getattr(row, name) for name in names}


def _document_rows(session: Session, model: Any, document: uuid.UUID) -> Iterator[dict]:
    order = model.chunk_index if model is DocumentChunk else model.element_index
    rows = session.exec(
        select(model)
        .where(model.document_id == document)
        .order_by(col(order), col(model.id))
        .execution_options(stream_results=True, yield_per=100)
    )
    try:
        for row in rows:
            yield row.model_dump(exclude={"tenant_id", "project_branch_id", "search_vector"})
    finally:
        rows.close()


def _pipeline(session: Session, source: Any) -> dict[str, Any]:
    from backend.modules.managed_pipelines.definitions.state import (
        definition_to_parts,
        rows_to_node_specs,
        rows_to_trigger_specs,
    )

    nodes, triggers = definition_to_parts(session, source)
    return {
        **fields(source, FIELDS[AssetKind.WORKFLOW_AUTOMATION]),
        "triggers_enabled": source.triggers_enabled,
        "nodes": [node.model_dump(mode="json") for node in rows_to_node_specs(nodes)],
        "triggers": [
            trigger.model_dump(mode="json") for trigger in rows_to_trigger_specs(triggers)
        ],
    }


def _configuration(
    session: Session, kind: AssetKind, source: Any, base: str, writer: ArchiveWriter
) -> None:
    value = deepcopy(fields(source, FIELDS[kind]))
    if kind == AssetKind.CONNECTOR:
        value["config_json"] = configuration(kind, source)["config_json"]
    elif kind == AssetKind.WORKFLOW_AUTOMATION:
        value = _pipeline(session, source)
    elif kind == AssetKind.TRANSFORM:
        from backend.models.transforms.tests import TransformTest

        value.update(fields(source, ("schedule_cron", "auto_rerun_on_upstream")))
        tests = session.exec(
            select(TransformTest)
            .where(TransformTest.transform_id == source.id)
            .order_by(col(TransformTest.id))
            .execution_options(stream_results=True, yield_per=100)
        )
        try:
            writer.rows(
                base + "/tests.json",
                (
                    fields(test, ("name", "description", "fixture_inputs", "expected_output"))
                    for test in tests
                ),
            )
        finally:
            tests.close()
    writer.json(base + "/configuration.json", value)


def _workspace_links(source: Any, writer: ArchiveWriter) -> AttachmentLinks:
    links = AttachmentLinks(source.id, source.id)
    for value in (source.materialized_text, source.legacy_blocknote_json, source.settings_json):
        links.json(value)
    if source.blob_key:
        reader = get_object_storage().range_reader(source.blob_key)
        with io.BufferedReader(ObjectReadStream(reader, writer.checkpoint), CHUNK_BYTES) as stream:
            with zipfile.ZipFile(stream) as package:
                for member in package.infolist():
                    writer.checkpoint()
                    if member.is_dir() or not member.filename.endswith((".xml", ".rels")):
                        continue
                    with package.open(member) as content:
                        tail = b""
                        while chunk := content.read(256 * 1024):
                            writer.checkpoint()
                            value = tail + chunk
                            links.replace(value)
                            tail = value[-256:]
    return links


def _document(
    session: Session, project: uuid.UUID, source: Any, base: str, writer: ArchiveWriter
) -> frozenset[uuid.UUID]:
    captured = admitted_document_payload_evidence(session, project, source.id, "export")
    writer.json(
        base + "/document.json",
        fields(source, ("title", "source_path", "mime_type", "kind", "extra_metadata")),
    )
    if source.original_blob_key is not None:
        filename = source.source_path.replace("\\", "/").rsplit("/", 1)[-1]
        writer.blob(
            base + "/" + archive_segment(filename or "original", source.id),
            source.original_blob_key,
        )
    writer.rows(base + "/chunks.json", _document_rows(session, DocumentChunk, source.id))
    writer.rows(base + "/elements.json", _document_rows(session, DocumentElement, source.id))
    return captured | admitted_document_payload_evidence(session, project, source.id, "export")


def _spreadsheet(
    session: Session,
    project: uuid.UUID,
    user: AuthUser,
    source: Any,
    base: str,
    writer: ArchiveWriter,
    admit: Callable[[ItemRef], Any],
) -> frozenset[uuid.UUID]:
    """The authored workbook, plus the complete governed source a bound workbook reads."""
    from backend.api.spreadsheet_workspace.helpers import _read_spreadsheet_workspace

    workbook = _read_spreadsheet_workspace(source)
    writer.json(base + "/workbook.json", workbook.model_dump(mode="json"))
    bound = spreadsheet_binding(source)
    if bound is None:
        return frozenset()
    origin = admit(bound)
    if bound.type == AssetKind.DATATABLE.value:
        return export_datatable(session, user, origin, base + "/source", writer)
    return _document(session, project, origin, base + "/source", writer)


def _publication(
    session: Session,
    project: uuid.UUID,
    user: AuthUser,
    source: Any,
    base: str,
    writer: ArchiveWriter,
) -> None:
    """The published snapshot exactly as the publication detail reader returns it."""
    from backend.api.publications.helpers import extract_source_kind, pinned_version_info
    from backend.models.publishing import PublishedDatasetDetail

    verify_project_export_controls(
        session, project, user=user, operation=ProjectPolicyOperation.PUBLICATION_READ
    )
    detail = PublishedDatasetDetail.model_validate(source, from_attributes=True)
    detail.source_kind = extract_source_kind(source.payload)
    detail.pinned_version = pinned_version_info(session, source)
    writer.json(base + "/publication.json", detail.model_dump(mode="json"))


def _model(
    session: Session,
    source: Any,
    base: str,
    writer: ArchiveWriter,
    admit: Callable[[ItemRef], Any],
    snapshots: list[dict],
) -> None:
    from backend.modules.library.transfers.archive_model import export_model_history
    from backend.modules.library.transfers.archive_model_studio import model_source

    model_source(session, source, base, writer, snapshots)
    export_model_history(
        session,
        source,
        base,
        writer,
        lambda kind, identity: admit(ItemRef(kind.value, identity)),
        snapshots,
    )


def _reader_archive(
    session: Session,
    project: uuid.UUID,
    user: AuthUser,
    kind: AssetKind,
    source_id: uuid.UUID,
    base: str,
    writer: ArchiveWriter,
) -> dict[str, Any]:
    if kind == AssetKind.MODEL_STUDIO:
        from backend.modules.library.transfers.archive_model_studio import export_model_studio

        return export_model_studio(session, project, source_id, user, base, writer)
    if kind == AssetKind.CONVERSATION:
        from backend.modules.library.transfers.archive_conversation import export_conversation

        return export_conversation(session, project, source_id, user, base, writer)
    from backend.modules.library.transfers.archive_operation import export_operation

    return export_operation(session, project, source_id, user, base, writer)


def export_entry(
    session: Session,
    project: uuid.UUID,
    user: AuthUser,
    entry: PlannedEntry,
    writer: ArchiveWriter,
) -> dict[str, Any]:
    ref = ItemRef(entry.source_type, entry.source_id)
    source = source_or_404(session, project, user, ref, copy=False)
    assert_transfer_format(ref, source, copy=False)
    base = entry.relative_path
    captured: frozenset[uuid.UUID] = frozenset()
    references: set[ItemRef] = set()
    snapshots: list[dict] = []
    if ref.type in ("folder", "shortcut") and source.access_tuple_id is not None:
        captured |= frozenset({source.access_tuple_id})

    def admit(reference: ItemRef) -> Any:
        nonlocal captured
        row = source_or_404(session, project, user, reference, copy=False)
        captured |= evidence(session, project, reference, export=True)
        references.add(reference)
        return row

    if ref.type == "folder":
        writer.archive.mkdir(base + "/")
    elif ref.type == "shortcut":
        target = ItemRef(source.target_kind, source.target_id)
        admit(target)
        writer.json(
            base + "/shortcut.json", {"target": target.as_json(), "name": source.name_override}
        )
    else:
        kind = AssetKind(ref.type)
        captured |= evidence(session, project, ref, export=True)
        if kind == AssetKind.FILE:
            writer.json(
                base + "/file.json", fields(source, ("filename", "content_type", "size_bytes"))
            )
            writer.blob(base + "/" + archive_segment(source.filename, source.id), source.blob_key)
        elif kind == AssetKind.DOCUMENT:
            captured |= _document(session, project, source, base, writer)
        elif kind == AssetKind.DOCUMENT_WORKSPACE:
            links = _workspace_links(source, writer)
            writer.json(
                base + "/document.json",
                fields(
                    source,
                    (
                        "name",
                        "description",
                        "content_format",
                        "materialized_text",
                        "legacy_blocknote_json",
                        "settings_json",
                        "format",
                    ),
                ),
            )
            if source.blob_key is not None:
                writer.blob(base + "/document." + (source.format or "docx"), source.blob_key)
            attachments = session.exec(
                select(DocumentWorkspaceAttachment)
                .where(DocumentWorkspaceAttachment.workspace_id == source.id)
                .order_by(col(DocumentWorkspaceAttachment.id))
                .execution_options(stream_results=True, yield_per=100)
            )
            attached: set[uuid.UUID] = set()
            try:
                for attachment in attachments:
                    attached.add(attachment.id)
                    path = (
                        base + "/attachments/" + archive_segment(attachment.filename, attachment.id)
                    )
                    writer.blob(path, attachment.blob_key)
                    writer.json(
                        path + ".json",
                        fields(attachment, ("id", "filename", "content_type", "size_bytes")),
                    )
            finally:
                attachments.close()
            if not links.referenced_ids <= attached:
                raise HTTPException(404, "An attached file is unavailable")
        elif kind == AssetKind.SPREADSHEET_WORKSPACE:
            captured |= _spreadsheet(session, project, user, source, base, writer, admit)
        elif kind == AssetKind.DATATABLE:
            captured |= export_datatable(session, user, source, base, writer)
        elif kind in (AssetKind.VIDEO, AssetKind.VIDEO_WORKSPACE):
            video = (
                admit(ItemRef("video", source.video_id))
                if kind == AssetKind.VIDEO_WORKSPACE
                else source
            )
            file = admit(ItemRef("file", video.source_file_id))
            writer.blob(base + "/" + archive_segment(file.filename, file.id), file.blob_key)
            writer.json(
                base + "/video.json",
                fields(
                    video,
                    (
                        "name",
                        "content_type",
                        "size_bytes",
                        "duration_seconds",
                        "width",
                        "height",
                        "technical_metadata",
                    ),
                ),
            )
            if kind == AssetKind.VIDEO_WORKSPACE:
                for marker in source.annotations_json:
                    if marker.get("entity_id"):
                        admit(ItemRef("entity", uuid.UUID(str(marker["entity_id"]))))
                writer.json(
                    base + "/workspace.json",
                    fields(
                        source,
                        (
                            "name",
                            "description",
                            "transcript_text",
                            "annotations_json",
                            "settings_json",
                        ),
                    ),
                )
        elif kind in FIELDS:
            _configuration(session, kind, source, base, writer)
            if kind == AssetKind.MODEL:
                _model(session, source, base, writer, admit, snapshots)
        elif kind == AssetKind.PUBLISHED_DATASET:
            _publication(session, project, user, source, base, writer)
        elif kind in ARCHIVE_READER_KINDS:
            receipt = _reader_archive(session, project, user, kind, entry.source_id, base, writer)
            snapshots.extend(receipt.get("model_snapshots", ()))
            captured |= frozenset(uuid.UUID(value) for value in receipt["tuple_ids"])
            references.update(
                ItemRef(value["type"], uuid.UUID(value["id"]))
                for value in receipt["references"]
                if (value["type"], value["id"]) != (ref.type, str(ref.id))
            )
        elif kind in (AssetKind.ENTITY, AssetKind.RELATIONSHIP):
            from backend.modules.ontology.record_rendering import render_entity

            verify_project_capability(session, project, user, "ontology.data.read")
            if kind == AssetKind.ENTITY:
                value = render_entity(session, source, operation="export")
            else:
                from backend.modules.ontology.read_models.service import relationship_read_model

                value = relationship_read_model(session, source, operation="export")
            if value is None:
                raise HTTPException(403, "This item's complete export is unavailable")
            if kind == AssetKind.ENTITY:
                from backend.modules.ontology.entity_sources import entity_source_listing

                value["sources"] = entity_source_listing(session, source)
                value["source_documents"] = [
                    row["document_id"] for row in value["sources"] if row.get("document_id")
                ]
            writer.json(base + "/record.json", value)
        elif kind == AssetKind.TABULAR_ONTOLOGY_MAPPING:
            admit(ItemRef("datatable", source.datatable_id))
            writer.json(
                base + "/mapping.json",
                fields(
                    source,
                    (
                        "name",
                        "datatable_id",
                        "version",
                        "status",
                        "schema_fingerprint",
                        "mapping_config",
                    ),
                ),
            )
        else:
            raise HTTPException(422, "This item's archive format is unavailable")
        captured |= evidence(session, project, ref, export=True)
    # Re-admit every original after streaming. The archive cannot publish bytes
    # from an item whose access was withdrawn during a long object read.
    for reference in references:
        source_or_404(session, project, user, reference, copy=False)
        captured |= evidence(session, project, reference, export=True)
    source_or_404(session, project, user, ref, copy=False)
    from backend.modules.library.transfers.model_access import finish_snapshots

    captured |= frozenset(finish_snapshots(session, snapshots))
    return {
        "model_snapshots": snapshots,
        "tuple_ids": sorted(map(str, captured)),
        "references": [
            ref.as_json()
            for ref in sorted(references, key=lambda value: (value.type, str(value.id)))
        ],
    }
