"""Complete operation decisions, immutable policy revisions, inputs and audit events."""

from __future__ import annotations

import io
import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.api.ontology.operation_detail_reads import _input_snapshot_read
from backend.api.ontology.operation_graph_visibility import graph_snapshot_ids
from backend.api.ontology.operations_context import _run_reads_with_context
from backend.api.ontology.operations_schemas import OperationEventRead, OperationTypeRevisionRead
from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.models.knowledge.ontology_operation_type_revisions import OntologyOperationTypeRevision
from backend.models.knowledge.ontology_operations import OntologyOperationEvent
from backend.modules.assets import AssetKind
from backend.modules.library.transfers.archive_access import ArchiveAccess
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.ontology.operations.input_snapshots import (
    SNAPSHOT_SHA_KEY,
    InputSnapshotIntegrityError,
    load_verified_input_snapshot,
)
from backend.modules.ontology.operations.run_scope import in_recorded_scope


def export_operation(
    session: Session,
    project: uuid.UUID,
    identity: uuid.UUID,
    user: AuthUser,
    base: str,
    writer: ArchiveWriter,
) -> dict[str, Any]:
    access = ArchiveAccess(session, project, user, extra_capabilities=("operation.type.read",))
    source = access.load(AssetKind.ONTOLOGY_OPERATION, identity)
    authz = verify_project_capability(session, project, user, "operation.run.read")
    verify_project_capability(session, project, user, "operation.type.read")

    def write() -> dict[str, Any]:
        access.load(AssetKind.ENTITY, source.target_entity_id)
        entities, relationships, valid = graph_snapshot_ids(source)
        if not valid:
            raise HTTPException(409, "The operation's recorded input is unavailable")
        for kind, identities in (
            (AssetKind.ENTITY, entities),
            (AssetKind.RELATIONSHIP, relationships),
        ):
            for source_id in sorted(identities):
                writer.checkpoint()
                access.load(kind, source_id)
        read = _run_reads_with_context(
            session,
            [source],
            caller_capabilities=authz.capabilities,
        )[0]
        if read.parameters_withheld or (source.result and not read.result):
            raise HTTPException(403, "The operation's complete content is unavailable")
        if SNAPSHOT_SHA_KEY in (source.result or {}):
            try:
                snapshot = _input_snapshot_read(
                    session,
                    run=source,
                )
            except InputSnapshotIntegrityError as exc:
                raise HTTPException(409, "The operation's recorded input is unavailable") from exc
            if snapshot["withheld"]:
                raise HTTPException(403, "The operation's complete content is unavailable")
            writer.json(base + "/input-snapshot.json", snapshot)
            original, _ = load_verified_input_snapshot(session, source)
            writer.stream(
                base + "/input-snapshot.original.json",
                io.BytesIO(original.snapshot.encode("utf-8")),
            )
        writer.json(base + "/record.json", source.model_dump())
        writer.json(base + "/operation.json", read.model_dump(mode="json"))
        revision_ids = {
            value
            for value in (
                source.operation_type_revision_id,
                source.executed_operation_type_revision_id,
            )
            if value is not None
        }
        revisions = session.exec(
            select(OntologyOperationTypeRevision)
            .where(
                col(OntologyOperationTypeRevision.id).in_(revision_ids),
                OntologyOperationTypeRevision.operation_type_id == source.operation_type_id,
                OntologyOperationTypeRevision.project_id == project,
                col(OntologyOperationTypeRevision.tenant_id).is_not_distinct_from(source.tenant_id),
            )
            .order_by(col(OntologyOperationTypeRevision.revision))
        ).all()
        if len(revisions) != len(revision_ids):
            raise HTTPException(404, "The operation's policy history is unavailable")
        writer.rows(
            base + "/policy-revisions.json",
            (
                OperationTypeRevisionRead.model_validate(row).model_dump(mode="json")
                for row in revisions
            ),
        )
        events = session.exec(
            select(OntologyOperationEvent)
            .where(
                OntologyOperationEvent.operation_run_id == source.id,
                OntologyOperationEvent.project_id == project,
                col(OntologyOperationEvent.tenant_id).is_not_distinct_from(source.tenant_id),
            )
            .order_by(col(OntologyOperationEvent.created_at), col(OntologyOperationEvent.id))
            .execution_options(stream_results=True, yield_per=100)
        )
        try:
            writer.rows(
                base + "/events.json",
                (OperationEventRead.model_validate(row).model_dump(mode="json") for row in events),
            )
        finally:
            events.close()
        verify_project_capability(session, project, user, "operation.type.read")
        return access.finish()

    return in_recorded_scope(source, write, session=session)
