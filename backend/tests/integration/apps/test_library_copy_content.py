"""Real content copies retain bytes and independent restrictions on runtime SQL."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.workspaces.app import AppWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library import operations as library
from backend.modules.library.authorization import authorize_call
from backend.modules.library.transfers.copy_configuration import clone_configuration
from backend.modules.library.transfers.copy_file import clone_file
from backend.modules.library.transfers.copy_spreadsheet import clone_spreadsheet
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize(
    "kind", [AssetKind.APP_WORKSPACE, AssetKind.FILE, AssetKind.SPREADSHEET_WORKSPACE]
)
def test_copy_preserves_complete_content_and_survives_source_declassification(
    monkeypatch,
    tmp_path,
    engine: Engine,
    owner_engine: Engine,
    access_fixture: AccessFixture,
    kind: AssetKind,
):
    from backend.modules.library.transfers import blob_stream
    from backend.modules.object_storage import transaction_writes

    f = access_fixture
    job_id, lease, source_policy, grant_id = (uuid.uuid4() for _ in range(4))
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(blob_stream, "get_object_storage", lambda: storage)
    monkeypatch.setattr(transaction_writes, "get_object_storage", lambda: storage)
    content = bytes(range(256)) * 10000
    storage.put("source/original", content, content_type="application/octet-stream")
    code = "export const value = " + repr("Complete source " * 5000)
    workbook = {
        "id": "source-workbook",
        "sheets": {"sheet": {"cellData": {"0": {"0": {"v": code}, "1": {"f": "=A1"}}}}},
        "resources": [{"name": "charts", "data": {"full": code}}],
    }
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": actor.user_id},
        )
        root = library.project_root(owner, f.project)
        if kind == AssetKind.APP_WORKSPACE:
            source = AppWorkspace(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Source app",
                source_files={"src/main.tsx": code},
                source_directories=["empty/"],
                dependencies={"react": "19.0.0"},
            )
        elif kind == AssetKind.FILE:
            source = FileAsset(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Source file",
                filename="original.bin",
                blob_key="source/original",
                size_bytes=len(content),
                content_type="application/octet-stream",
            )
        else:
            source = SpreadsheetWorkspace(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Authored workbook",
                state_json=workbook,
            )
        owner.add(source)
        owner.flush()
        source_id = source.id
        replace_source_contributions(
            owner,
            f.project,
            source_kind="direct",
            source_id=source_policy,
            contributions=[
                Contribution(
                    kind,
                    source_id,
                    AccessRequirements(
                        scopes=frozenset([ScopeRequirement(f.dimension, frozenset([f.first]))])
                    ),
                )
            ],
        )
        replace_principal_grants(
            owner,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=grant_id,
            key_ids=[f.first],
        )
        owner.add(
            LibraryTransfer(
                id=job_id,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=actor.user_id,
                state="running",
                plan_ready=True,
                total=1,
                request={
                    "operation": "copy",
                    "items": [{"type": kind.value, "id": str(source_id)}],
                },
                lease_token=lease,
                lease_until=utcnow() + timedelta(minutes=5),
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        owner.flush()
        owner.add(
            LibraryTransferEntry(
                job_id=job_id,
                ordinal=0,
                source_type=kind.value,
                source_id=source_id,
                name="Source",
                relative_path="Source",
            )
        )
        owner.commit()
    try:
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            library_folder_scope(root),
            Session(engine) as session,
        ):
            if kind == AssetKind.APP_WORKSPACE:
                target, captured = clone_configuration(
                    session, f.project, source_id, kind, actor, job_id, lambda: None
                )
                assert target.source_files == {"src/main.tsx": code}
                assert target.source_directories == ["empty/"] and target.dependencies == {
                    "react": "19.0.0"
                }
            elif kind == AssetKind.FILE:
                target, captured = clone_file(
                    session, f.project, source_id, actor, job_id, lambda: None
                )
                assert target.blob_key != "source/original"
                assert storage.get(target.blob_key) == content
            else:
                target, captured = clone_spreadsheet(
                    session, f.project, source_id, actor, job_id, lambda: None
                )
                assert target.state_json == workbook
                assert target.data_source_kind == "blank"
                assert target.data_source_id is None and target.source_document_id is None
            params = {
                "project": f.project,
                "job": job_id,
                "lease": lease,
                "source": json.dumps(
                    {
                        "type": kind.value,
                        "id": str(source_id),
                        "tuple_ids": sorted(map(str, captured)),
                    }
                ),
                "target": json.dumps({"type": kind.value, "id": str(target.id)}),
            }
            authorize_call(session, actor, "transfer_record", params)
            session.execute(
                text(
                    "SELECT lodge_library_transfer_record(:project,:job,:lease,"
                    "CAST(:source AS jsonb),CAST(:target AS jsonb))"
                ),
                params,
            )
            target_id = target.id
            session.commit()
        with Session(owner_engine) as owner:
            replace_source_contributions(
                owner, f.project, source_kind="direct", source_id=source_policy, contributions=[]
            )
            replace_principal_grants(
                owner, f.project, f.principal, source_kind="direct", source_id=grant_id, key_ids=[]
            )
            owner.commit()
        model = {
            AssetKind.APP_WORKSPACE: AppWorkspace,
            AssetKind.FILE: FileAsset,
            AssetKind.SPREADSHEET_WORKSPACE: SpreadsheetWorkspace,
        }[kind]
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert session.get(model, source_id) is not None
            assert session.get(model, target_id) is None
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM domain_events WHERE actor_id=CAST(:actor AS uuid)"),
                {"actor": actor.user_id},
            )
            connection.execute(
                text("DELETE FROM asset_edges WHERE created_by=CAST(:actor AS uuid)"),
                {"actor": actor.user_id},
            )
            connection.execute(text("DELETE FROM projects WHERE id=:id"), {"id": f.project})
