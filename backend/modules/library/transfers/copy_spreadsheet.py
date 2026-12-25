"""Copy a workbook, keeping a bound workbook's reference to the same governed source.

A bound workbook is a view over its table or imported document. The copy keeps
that binding instead of snapshotting the source: later reads and syncs go
through the source's governed reader as the person opening the copy, and the
source's requirements follow the copy through the same binding lineage that
created the original. The authored workbook state, including cells already
disclosed to everyone who can open the original, is copied as it is.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from copy import deepcopy

from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.models.assets.edges import EmitterEnvelope
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import (
    assert_transfer_format,
    evidence,
    source_or_404,
    spreadsheet_binding,
)
from backend.modules.library.transfers.copy_configuration import (
    copy_input_scope,
    copy_name,
    record_copy,
)
from backend.modules.lineage.service import record_edge


def clone_spreadsheet(
    session: Session,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    user: AuthUser,
    job_id: uuid.UUID,
    checkpoint: Callable[[], None],
) -> tuple[SpreadsheetWorkspace, frozenset[uuid.UUID]]:
    kind = AssetKind.SPREADSHEET_WORKSPACE
    source_or_404(session, project_id, user, ItemRef(kind.value, source_id), copy=True)
    source = session.exec(
        select(SpreadsheetWorkspace)
        .where(SpreadsheetWorkspace.id == source_id)
        .with_for_update(read=True)
    ).one()
    assert_transfer_format(ItemRef(kind.value, source_id), source, copy=True)
    captured = evidence(session, project_id, ItemRef(kind.value, source_id), export=False)
    bound = spreadsheet_binding(source)
    if bound is not None:
        # The copier must be able to read the source the copy will keep reading.
        source_or_404(session, project_id, user, bound, copy=False)
        captured |= evidence(session, project_id, bound, export=False)
    checkpoint()
    target_id = uuid.uuid4()
    target = SpreadsheetWorkspace(
        id=target_id,
        project_id=project_id,
        tenant_id=source.tenant_id,
        name=copy_name(kind, source.name, target_id),
        description=source.description,
        data_source_kind=source.data_source_kind,
        data_source_id=source.data_source_id,
        source_document_id=source.source_document_id,
        # The copied state holds the same table version as the original.
        seeded_transaction_id=source.seeded_transaction_id,
        state_json=deepcopy(source.state_json),
    )
    with copy_input_scope(session, project_id, user, kind.value, target_id):
        session.add(target)
        session.flush()
    if bound is not None:
        _record_binding(session, bound, target, user, job_id)
    record_copy(session, kind, source, target, user, job_id)
    return target, captured


def _record_binding(
    session: Session,
    bound: ItemRef,
    target: SpreadsheetWorkspace,
    user: AuthUser,
    job_id: uuid.UUID,
) -> None:
    """The same binding edge a workbook created from this source records."""
    actor = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    edge_id = uuid.uuid4()
    datatable = bound.type == AssetKind.DATATABLE.value
    with copy_input_scope(session, target.project_id, user, "asset_edge", edge_id):
        record_edge(
            session,
            edge_id=edge_id,
            upstream_kind=AssetKind(bound.type),
            upstream_id=bound.id,
            downstream_kind=AssetKind.SPREADSHEET_WORKSPACE,
            downstream_id=target.id,
            edge_type="derived_from" if datatable else "edited_from",
            tenant_id=target.tenant_id,
            created_by=actor,
            edge_metadata=(
                {"transfer_id": str(job_id)}
                if datatable
                else {"mode": "source_workbook_workspace", "transfer_id": str(job_id)}
            ),
            emitter=EmitterEnvelope(
                emitter_kind="user_direct" if actor else "system",
                user_id=actor,
                extra={"principal_kind": user.principal_kind, "principal_id": user.user_id},
            ),
        )
