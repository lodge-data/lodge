"""Real research HTTP admission reaches the governed ontology control tool."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.events import AgentEvent
from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.models.access.role_definitions import RoleDefinition
from backend.models.communications.conversations import (
    NATIVE_MODEL_ADMISSIONS_KEY,
    Conversation,
    Message,
)
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
)
from backend.modules.ontology.identity_resolution.model_delegation import (
    validate_model_delegation,
)
from backend.tests.api.agent.conversation_test_helpers import install_stream_fakes, wait_for_stream_task
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.http_fixtures import _token_for
from backend.tests.support.model_admission_cases import model_admission_case as model_admission_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("boundary", ["native", "key_resume", "foreign_conversation"])
def test_actual_research_turn_preserves_native_ontology_admission_boundaries(
    app, model_admission_case, monkeypatch, boundary
):
    case = model_admission_case
    f = case.f
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions
    from backend.models.access.users import User

    monkeypatch.setattr(sessions, "_session_factory", case.factory)
    monkeypatch.setattr(
        dependencies, "_auth_provider", LocalAuthProvider(session_factory=case.factory)
    )
    install_stream_fakes(monkeypatch, case.factory)
    app.add_middleware(AuthzMemoMiddleware)
    results = []
    queued = []
    monkeypatch.setattr(
        "backend.workers.entity_resolution.enqueue_entity_resolution_run",
        lambda *, run_id: queued.append(run_id),
    )

    class NativeControlLoop:
        def __init__(self, **kwargs):
            self.full_messages = []
            self.total_input_tokens = self.total_output_tokens = 0
            self.total_cached_input_tokens = 0
            shell = next((tool for tool in kwargs["tools"] if tool.name() == "execute_shell"), None)
            capabilities = shell._capabilities if shell is not None else kwargs["tools"]
            assert any(tool.name() == "control_ontology_workspace" for tool in capabilities), [
                tool.name() for tool in capabilities
            ]
            self.tool = next(
                tool for tool in capabilities if tool.name() == "control_ontology_workspace"
            )
            self.tool.set_invocation_context(
                AgentInvocationContext(
                    conversation_id=(
                        uuid.uuid4() if boundary == "foreign_conversation" else case.conversation_id
                    ),
                    model_id="hermetic-codex-agent",
                    tool_name=self.tool.name(),
                    tool_call_id="native-m2-admission",
                    turn_index=0,
                    user_id=f.requester,
                )
            )

        async def run(self, messages):
            result = await self.tool.execute(
                {
                    "action": "start_resolution_run",
                    "workspace_id": str(case.workspace_id),
                    "contract_id": str(f.contract.id),
                }
            )
            results.append(result)
            self.full_messages = messages + [{"role": "assistant", "content": "Queued"}]
            yield AgentEvent(type="text", data={"text": "Queued"})
            yield AgentEvent(type="done", data={})

    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", NativeControlLoop)
    with Session(f.world.owner_engine) as owner:
        role_id = owner.scalar(
            text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.world.f.project, "u": f.requester},
        )
        role = owner.get(RoleDefinition, role_id)
        role.capabilities = sorted(set(role.capabilities) | {"ontology.schema.write"})
        owner.add(role)
        owner.commit()
        token = _token_for(owner.get(User, f.requester))
    with TestClient(
        app,
        headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)},
    ) as client:
        authored = client.post(
            "/api/admin/entity-resolution-contracts",
            json={
                "project_id": str(f.world.f.project),
                "entity_type_name": f.contract.entity_type_name,
                "strategy": "probabilistic_auto",
                "splink_blocking_config": f.config,
                "qa_sample_size": 0,
                "metadata_json": {
                    "binary_fs_scorer": {
                        "enabled": True,
                        "acknowledged_binary_entity_type": True,
                        "comparisons": [{"field": "canonical_name"}],
                    }
                },
            },
        )
        assert authored.status_code == 201, authored.text
        assert "model_requester_delegation" not in authored.text
        with Session(f.world.owner_engine) as owner:
            f.contract = owner.get(EntityResolutionContract, uuid.UUID(authored.json()["id"]))
            owner.expunge(f.contract)
            if boundary == "key_resume":
                conversation = owner.get(Conversation, case.conversation_id)
                conversation.origin_api_key_ids = [str(uuid.uuid4())]
                owner.add(conversation)
                owner.commit()
        response = client.post(
            "/api/research/stream",
            json={
                "project_id": str(f.world.f.project),
                "conversation_id": str(case.conversation_id),
                "question": "Run the approved resolution contract",
            },
        )
        assert response.status_code == 200, response.text
        wait_for_stream_task()
        transcript = client.get(f"/api/research/conversations/{case.conversation_id}")
        assert transcript.status_code == 200, transcript.text
        assert NATIVE_MODEL_ADMISSIONS_KEY not in transcript.text
        if queued:
            persisted = client.get(f"/api/admin/entity-resolution-runs/{queued[0]}")
            assert persisted.status_code == 200, persisted.text
            assert MODEL_REQUESTER_KEY not in persisted.text
    assert len(results) == 1, response.text
    if boundary != "native":
        assert "error" in results[0], results[0]
        assert queued == []
        with Session(f.world.owner_engine) as owner:
            assert (
                owner.exec(
                    select(EntityResolutionRun).where(
                        EntityResolutionRun.contract_id == f.contract.id
                    )
                ).all()
                == []
            )
        return
    assert "error" not in results[0], results[0]
    assert len(queued) == 1
    with Session(f.world.owner_engine) as owner:
        run = owner.get(EntityResolutionRun, queued[0])
        assert run.created_by == f.requester
        receipt = run.metadata_json[MODEL_REQUESTER_KEY]
        assert (
            validate_model_delegation(
                receipt,
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                project_branch_id=None,
                blocking_config=f.config,
                contract_id=f.contract.id,
                contract_version=f.contract.version,
            )
            == receipt
        )
        assert receipt["actor_id"] == str(f.requester)
        assert f.requester != uuid.UUID(f.case.user.user_id)
        messages = owner.exec(
            select(Message).where(
                Message.conversation_id == case.conversation_id, Message.role == "user"
            )
        ).all()
        assert len(messages) == 2
        assert all(NATIVE_MODEL_ADMISSIONS_KEY in message.metadata_json for message in messages)
        assert NATIVE_MODEL_ADMISSIONS_KEY not in response.text
