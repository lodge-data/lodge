"""Shell attachment staging must deny data without disabling computation."""

from types import SimpleNamespace

import pytest

from backend.core.agent.run_python import input_staging
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.tests.contracts.agent.test_access_role_boundaries import _caller
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_operation,
    restrict_record,
)

pytestmark = pytest.mark.contract


@pytest.mark.parametrize(
    ("restriction", "entitled"),
    [
        ("content-capability", False),
        ("read", False),
        ("read", True),
        ("agent", False),
        ("agent", True),
        ("agent-field", False),
        (None, False),
    ],
)
def test_attachment_download_enforces_current_data_authority(
    db_session, session_factory, project, normal_user, monkeypatch, tmp_path, restriction, entitled
):
    capabilities = ["project.read", "agent.use", "agent.shell.use", "asset.read.metadata"]
    if restriction != "content-capability":
        capabilities.append("asset.read.content")
    caller = _caller(db_session, project, normal_user, capabilities)
    conversation = Conversation(
        project_id=project.id, tenant_id=project.tenant_id, user_id=normal_user.id
    )
    asset = FileAsset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Attachment",
        filename="attachment.txt",
        blob_key="protected-attachment",
        size_bytes=6,
    )
    db_session.add_all([conversation, asset])
    db_session.flush()
    db_session.add(
        AgentProjectAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            asset_kind="file",
            asset_id=asset.id,
            display_name="Attachment",
        )
    )
    if restriction in {"read", "agent", "agent-field"}:
        defined = define_dimension(db_session, project, "team", ["staff"])
        if restriction == "read":
            restrict_record(db_session, defined, "files", asset.id, "staff")
        else:
            restrict_operation(
                db_session,
                defined,
                "file",
                asset.id,
                "agent",
                "staff",
                property_name="content" if restriction == "agent-field" else None,
            )
        if entitled:
            grant_principal(
                db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff"
            )
    db_session.commit()
    downloads = []

    def download_to(key, destination):
        downloads.append(key)
        destination.write(b"secret")
        return 6

    monkeypatch.setattr(
        input_staging, "get_object_storage", lambda: SimpleNamespace(download_to=download_to)
    )
    workdir = tmp_path / "session"
    (workdir / "inputs").mkdir(parents=True)
    result = input_staging.stage_conversation_inputs(
        session_factory=session_factory,
        project_id=project.id,
        user_or_id=caller,
        conversation_id=conversation.id,
        workdir=workdir,
    )
    if restriction is None or entitled:
        assert downloads == ["protected-attachment"]
        assert result[0]["path"] == "inputs/attachment.txt"
        assert (workdir / "inputs" / "attachment.txt").read_bytes() == b"secret"
    else:
        assert not downloads
        assert not result
        assert not list((workdir / "inputs").iterdir())
