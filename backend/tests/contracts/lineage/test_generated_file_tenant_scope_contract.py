from __future__ import annotations

import asyncio
import uuid
from base64 import b64encode
from contextlib import contextmanager

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.agent_project_assets import record_generated_file_asset
from backend.core.agent.artifact_materialization_tool import MaterializeArtifactTool
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.run_python.tool import RunPythonTool
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.unit


def _legacy_project(
    session: Session,
    *,
    owner: User,
    name: str,
) -> tuple[Project, Conversation]:
    project = Project(
        id=uuid.uuid4(),
        tenant_id=None,
        name=name,
        owner_id=owner.id,
    )
    session.add(project)
    session.flush()
    conversation = Conversation(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=project.id,
        user_id=owner.id,
        title=name,
    )
    session.add(conversation)
    session.flush()
    return project, conversation


def _assert_generated_file_scope(
    session: Session,
    *,
    conversation: Conversation,
    asset_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    file_asset = session.get(FileAsset, asset_id)
    assert file_asset is not None
    assert file_asset.tenant_id == tenant_id

    attachment = session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.conversation_id == conversation.id)
        .where(AgentProjectAsset.asset_id == asset_id)
    ).one()
    assert attachment.tenant_id == tenant_id

    edge = session.exec(
        select(AssetEdge)
        .where(col(AssetEdge.upstream_id) == conversation.id)
        .where(col(AssetEdge.downstream_id) == asset_id)
        .where(col(AssetEdge.edge_type) == "generated_from")
    ).one()
    assert edge.tenant_id == tenant_id


def test_materialize_artifact_supports_same_project_tenantless_lineage(
    db_session: Session,
    admin_user: User,
) -> None:
    project, conversation = _legacy_project(
        db_session,
        owner=admin_user,
        name="Legacy materialized artifact",
    )

    @contextmanager
    def session_factory():
        yield db_session

    tool = MaterializeArtifactTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=None,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="materialize-tenantless",
            turn_index=1,
            user_id=admin_user.id,
        )
    )

    result = asyncio.run(
        tool.execute(
            {
                "filename": "batch-05.json",
                "content_type": "application/json",
                "content_base64": b64encode(b'{"batch": 5}').decode("ascii"),
            }
        )
    )

    assert "error" not in result, result
    _assert_generated_file_scope(
        db_session,
        conversation=conversation,
        asset_id=uuid.UUID(result["asset"]["asset_id"]),
        tenant_id=None,
    )


def test_deliver_file_supports_same_project_tenantless_lineage(
    db_session: Session,
    admin_user: User,
) -> None:
    project, conversation = _legacy_project(
        db_session,
        owner=admin_user,
        name="Legacy delivered artifact",
    )

    @contextmanager
    def session_factory():
        yield db_session

    tool = RunPythonTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=None,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="deliver-tenantless",
            turn_index=1,
            user_id=admin_user.id,
        )
    )
    output = session_workdir(conversation.id) / "outputs" / "batch-05.json"
    output.write_bytes(b'{"batch": 5}')

    result = asyncio.run(
        tool.execute(
            {
                "action": "deliver_file",
                "path": "outputs/batch-05.json",
                "content_type": "application/json",
            }
        )
    )

    assert "error" not in result, result
    _assert_generated_file_scope(
        db_session,
        conversation=conversation,
        asset_id=uuid.UUID(result["asset"]["asset_id"]),
        tenant_id=None,
    )

    original_asset_id = uuid.UUID(result["asset"]["asset_id"])
    output.write_bytes(b'{"batch": 5, "revised": true}')
    revised = asyncio.run(
        tool.execute(
            {
                "action": "deliver_file",
                "path": "outputs/batch-05.json",
                "content_type": "application/json",
            }
        )
    )

    assert "error" not in revised, revised
    assert uuid.UUID(revised["asset"]["asset_id"]) == original_asset_id
    assert revised["asset"]["version"] == 2
    revision_edge = db_session.exec(
        select(AssetEdge)
        .where(col(AssetEdge.upstream_id) == conversation.id)
        .where(col(AssetEdge.downstream_id) == original_asset_id)
        .where(col(AssetEdge.edge_type) == "edited_from")
    ).one()
    assert revision_edge.tenant_id is None


@pytest.mark.parametrize("tool_kind", ["materialize_artifact", "deliver_file"])
def test_generated_file_routes_preserve_tenanted_project_scope(
    db_session: Session,
    project: Project,
    admin_user: User,
    tool_kind: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert project.tenant_id is not None
    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(Tenant(
            id=project.tenant_id, name="Artifact tenant", slug=f"artifact-{project.tenant_id}"
        ))
        db_session.flush()
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title=f"Tenanted {tool_kind}",
    )
    db_session.add(conversation)
    db_session.flush()

    @contextmanager
    def session_factory():
        yield db_session

    # Resource admission must see the same persisted tenant as the artifact writer.
    from backend.modules.metering import operation
    from backend.modules.object_storage import capacity

    monkeypatch.setattr(operation, "get_control_session", session_factory)
    monkeypatch.setattr(capacity, "get_control_session", session_factory)

    context = AgentInvocationContext(
        conversation_id=conversation.id,
        model_id="codex-test",
        tool_name=tool_kind,
        tool_call_id=f"{tool_kind}-tenanted",
        turn_index=1,
        user_id=admin_user.id,
    )
    if tool_kind == "materialize_artifact":
        tool = MaterializeArtifactTool(
            session_factory=session_factory,
            conversation_id=conversation.id,
            project_id=project.id,
            user_id=admin_user.id,
            auth_user=None,
        )
        tool.set_invocation_context(context)
        result = asyncio.run(
            tool.execute(
                {
                    "filename": "scoped.json",
                    "content_type": "application/json",
                    "content_base64": b64encode(b'{"scope": true}').decode("ascii"),
                }
            )
        )
    else:
        tool = RunPythonTool(
            session_factory=session_factory,
            conversation_id=conversation.id,
            project_id=project.id,
            user_id=admin_user.id,
            auth_user=None,
        )
        tool.set_invocation_context(context)
        output = session_workdir(conversation.id) / "outputs" / "scoped.json"
        output.write_bytes(b'{"scope": true}')
        result = asyncio.run(
            tool.execute(
                {
                    "action": "deliver_file",
                    "path": "outputs/scoped.json",
                    "content_type": "application/json",
                }
            )
        )

    assert "error" not in result, result
    _assert_generated_file_scope(
        db_session,
        conversation=conversation,
        asset_id=uuid.UUID(result["asset"]["asset_id"]),
        tenant_id=project.tenant_id,
    )


def test_generated_file_rejects_tenant_mismatch_before_persistence(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Reject cross-tenant file",
    )
    db_session.add(conversation)
    db_session.flush()

    with pytest.raises(ValueError, match="tenant_id does not match project"):
        record_generated_file_asset(
            db_session,
            conversation_id=conversation.id,
            project_id=project.id,
            tenant_id=uuid.uuid4(),
            actor_id=admin_user.id,
            content=b"must not persist",
            filename="wrong-tenant.txt",
            content_type="text/plain",
        )

    assert (
        db_session.exec(select(FileAsset).where(FileAsset.filename == "wrong-tenant.txt")).first()
        is None
    )
