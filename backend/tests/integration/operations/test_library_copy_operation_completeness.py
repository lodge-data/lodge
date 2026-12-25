"""Copy admission closes before bytes while export-only effects are unresolved."""

import uuid

import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.file_asset import FileAsset
from backend.modules.assets import AssetKind
from backend.modules.library.transfers import blob_stream
from backend.modules.library.transfers.copy_file import clone_file
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule, RecordSelector
from backend.tests.integration.access.test_access_operation_requirements import _create
from backend.tests.integration.access.test_access_rules_engine import _actor
from backend.tests.support.data_access import access_fixture as access_fixture


def test_actual_file_copy_refuses_pending_export_effect_before_reading_bytes(
    monkeypatch, tmp_path, engine, owner_engine, access_fixture
):
    f = access_fixture
    storage = LocalFilesystemBackend(tmp_path)
    storage.put("source/complete.bin", b"Complete source bytes" * 10000)
    monkeypatch.setattr(blob_stream, "get_object_storage", lambda: storage)
    with Session(owner_engine) as session:
        # The existing rule fixture grants assignment authority for the same
        # marking; this file rule remains independently unresolved.
        _create(session, f)
        file = FileAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Readable file",
            filename="complete.bin",
            content_type="application/octet-stream",
            blob_key="source/complete.bin",
            size_bytes=210000,
        )
        session.add(file)
        session.flush()
        identity = file.id
        create_rule(
            session,
            f.project,
            _actor(f),
            name="Pending export protection",
            rule=ClassificationRule(
                selector=RecordSelector(asset_kinds=frozenset({AssetKind.FILE})),
                markings=frozenset({f.marking}),
                operations=frozenset({"export"}),
            ),
        )
        session.commit()
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(FileAsset, identity) is not None
        with pytest.raises(DBAPIError) as denied:
            clone_file(session, f.project, identity, user, uuid.uuid4(), lambda: None)
        assert denied.value.orig.pgcode == "55000"
    assert set(storage.list()) == {"source/complete.bin"}
