"""Agent discovery stays read-only; binding uses the governed service and workspace receipt."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.core.agent.delegation import delegated_agent_tool_names
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.core.agent.ontology_workspace import platform_model_actions as actions
from backend.core.agent.ontology_workspace.control_schema import BRANCH_SAFE_ACTIONS
from backend.core.agent.tool_authority import domain_allows
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.modeling.publication_contracts import PlatformModelPublicationRead


@pytest.fixture
def agent(monkeypatch):
    state = SimpleNamespace(commits=0, rollbacks=0, checks=[], binds=[], audit=[], provenance=[])
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    profile, publication = uuid.uuid4(), uuid.uuid4()
    actor = SimpleNamespace(user_id=str(uuid.uuid4()))

    def commit():
        state.commits += 1

    session = SimpleNamespace(commit=commit)

    @contextmanager
    def factory():
        try:
            yield session
        except Exception:
            state.rollbacks += 1
            raise

    tool = OntologyWorkspaceControlTool(
        factory, project.id, auth_user=actor, fallback_workspace_id=str(project.id)
    )

    def require(session, *, required_capability):
        state.checks.append(required_capability)
        return project

    def provenance(session, workspace, **kwargs):
        validate_asset_locator(AssetKind.ONTOLOGY_STUDIO, kwargs["target_locator"])
        state.provenance.append(kwargs)
        return 1

    def bind(session, **kwargs):
        state.binds.append(kwargs)
        return SimpleNamespace(
            id=uuid.uuid4(),
            model_id=uuid.uuid4(),
            model_version_id=uuid.uuid4(),
            project_branch_id=current_project_branch_id(),
        )

    monkeypatch.setattr(tool, "_require_write_access", require)
    monkeypatch.setattr(tool, "_anchor_workspace", lambda *args: project)
    monkeypatch.setattr(tool, "_record_workspace_action", provenance)
    monkeypatch.setattr(actions, "bind_model", bind)
    monkeypatch.setattr(actions, "record_event", lambda **kwargs: state.audit.append(kwargs))
    row = PlatformModelPublicationRead(
        id=publication,
        name="Published encoder",
        role="entity_encoder",
        artifact_sha256="a" * 64,
        runtime_kind="lodge_m2_encoder",
        certification_eligible=True,
        available=True,
        unavailable_reason=None,
        permitted_serving_profile_ids=[profile],
    )
    monkeypatch.setattr(actions, "publication_catalog", lambda *args, **kwargs: [row])
    return SimpleNamespace(
        tool=tool,
        state=state,
        project=project,
        profile=profile,
        publication=publication,
        actor=actor,
    )


def binding_input(agent, **extra):
    return {
        "action": "bind_platform_model",
        "publication_id": str(agent.publication),
        "serving_profile_id": str(agent.profile),
        **extra,
    }


def test_discovery_requires_model_read_and_mints_no_binding_or_receipt(agent):
    result = agent.tool._execute_sync({"action": "list_platform_models"})
    assert agent.state.checks == ["ontology.workspace.read", "model.read"]
    assert result["models"][0]["permitted_serving_profile_ids"] == [str(agent.profile)]
    assert result["models"][0]["id"] == str(agent.publication)
    assert agent.tool.mutation_kind({"action": "list_platform_models"}) == "read"
    assert not agent.state.binds and not agent.state.commits
    assert not agent.state.audit and not agent.state.provenance
    assert "action_receipt" not in result


def test_binding_preserves_explicit_actor_branch_and_profile_and_emits_receipt(agent):
    branch = uuid.uuid4()
    with selected_branch_scope(branch):
        result = agent.tool._execute_sync(
            binding_input(agent, name="Chosen encoder", make_default_encoder=True)
        )
    assert "error" not in result
    assert agent.state.checks == ["ontology.workspace.administer", "model.write"]
    assert agent.state.binds == [
        {
            "project_id": agent.project.id,
            "publication_id": agent.publication,
            "serving_profile_id": agent.profile,
            "user": agent.actor,
            "name": "Chosen encoder",
            "make_default_encoder": True,
        }
    ]
    assert result["project_branch_id"] == str(branch)
    assert result["_provenance"] == {"emitted": True, "records": 1}
    assert result["action_receipt"]["target"]["model_id"] == result["model_id"]
    assert result["action_receipt"]["status"] == "Ready"
    assert agent.state.audit[0]["event_type"] == "model.publication.bound"
    assert agent.state.audit[0]["required"] is True
    assert agent.state.provenance[0]["action"] == "bind_platform_model"
    assert (
        agent.state.provenance[0]["extra"]["publication_binding"]["model_id"] == result["model_id"]
    )
    assert "model_id" not in agent.state.provenance[0]["extra"]
    assert agent.state.commits == 1


def test_binding_defaults_are_explicit_and_governed_service_refusal_is_preserved(
    agent, monkeypatch
):
    def refuse(session, **kwargs):
        assert kwargs["make_default_encoder"] is False and kwargs["name"] is None
        raise HTTPException(403, "Release permission is required")

    monkeypatch.setattr(actions, "bind_model", refuse)
    result = agent.tool._execute_sync(binding_input(agent))
    assert result == {"error": "Release permission is required"}
    assert agent.state.commits == 0 and agent.state.rollbacks == 1
    assert not agent.state.audit and not agent.state.provenance


@pytest.mark.parametrize("field", ["publication_id", "serving_profile_id"])
def test_invalid_identity_is_refused_before_binding(agent, field):
    with pytest.raises(ValueError):
        agent.tool._execute_sync(binding_input(agent, **{field: "not-an-id"}))
    assert not agent.state.binds and not agent.state.commits


def test_binding_cannot_commit_without_workspace_provenance(agent, monkeypatch):
    monkeypatch.setattr(agent.tool, "_record_workspace_action", lambda *args, **kwargs: 0)
    with pytest.raises(ValueError, match="recorded workspace action"):
        agent.tool._execute_sync(binding_input(agent))
    assert agent.state.commits == 0 and agent.state.rollbacks == 1


def test_platform_commands_are_exposed_with_explicit_branch_scoped_inputs(agent):
    properties = agent.tool.schema()["parameters"]["properties"]
    assert {"list_platform_models", "bind_platform_model"} <= set(properties["action"]["enum"])
    assert {"list_platform_models", "bind_platform_model"} <= BRANCH_SAFE_ACTIONS
    assert {"publication_id", "serving_profile_id", "make_default_encoder"} <= properties.keys()
    assert agent.tool.mutation_kind(binding_input(agent)) == "asset_state"


@pytest.mark.parametrize("capability", ["ontology.schema.write", "model.write"])
def test_mixed_action_discovery_admits_its_native_domains(agent, capability):
    assert domain_allows(agent.tool, frozenset({capability})) is True


@pytest.mark.parametrize(
    "capabilities", [frozenset(), frozenset({"model.release"}), frozenset({"model.read"})]
)
def test_mixed_action_discovery_does_not_admit_unrelated_authority(agent, capabilities):
    assert domain_allows(agent.tool, capabilities) is False


def test_model_reader_discovery_does_not_grant_ontology_definition_edits(agent, monkeypatch):
    from backend.core.agent import project_capabilities
    from backend.core.agent.ontology_workspace import control_tool

    held = frozenset({"ontology.workspace.read", "model.read"})
    monkeypatch.setattr(
        project_capabilities,
        "project_capabilities_or_none",
        lambda session, project, actor, *required: held if set(required) <= held else None,
    )
    monkeypatch.setattr(
        control_tool, "verify_project_export_controls", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(agent.tool, "_project", lambda session: agent.project)
    monkeypatch.setattr(
        agent.tool,
        "_require_write_access",
        OntologyWorkspaceControlTool._require_write_access.__get__(agent.tool),
    )
    assert domain_allows(agent.tool, held) is False
    assert agent.tool._execute_sync({"action": "list_platform_models"})["models"]
    with pytest.raises(ValueError, match="permission"):
        agent.tool._execute_sync({"action": "create_entity_type", "name": "forbidden"})
    assert not agent.state.commits and not agent.state.binds


@pytest.mark.parametrize(
    "capabilities",
    [
        {"agent.tool.write", "model.write", "model.release"},
        {"agent.tool.write", "ontology.schema.write"},
    ],
)
def test_actual_delegation_admits_native_writers(agent, capabilities):
    assert delegated_agent_tool_names([agent.tool], frozenset(capabilities)) == {agent.tool.name()}


@pytest.mark.parametrize(
    "capabilities",
    [
        {"model.read"},
        {"agent.tool.read", "model.read"},
        {"agent.tool.read", "model.release"},
        {"agent.tool.read", "asset.read.content"},
    ],
)
def test_actual_delegation_preserves_agent_and_domain_requirements(agent, capabilities):
    assert delegated_agent_tool_names([agent.tool], frozenset(capabilities)) == frozenset()


def test_agent_read_permission_cannot_spend_human_model_write_authority(agent, monkeypatch):
    from backend.core.agent import project_capabilities
    from backend.core.agent.ontology_workspace import control_tool

    held = frozenset(
        {
            "agent.tool.read",
            "ontology.workspace.read",
            "ontology.workspace.administer",
            "model.read",
            "model.write",
            "model.release",
        }
    )
    monkeypatch.setattr(
        project_capabilities,
        "project_capabilities_or_none",
        lambda session, project, actor, *required: held if set(required) <= held else None,
    )
    for gate in ("verify_project_export_controls", "verify_project_irb_active"):
        monkeypatch.setattr(control_tool, gate, lambda *args, **kwargs: None)
    monkeypatch.setattr(agent.tool, "_project", lambda session: agent.project)
    monkeypatch.setattr(
        agent.tool,
        "_require_write_access",
        OntologyWorkspaceControlTool._require_write_access.__get__(agent.tool),
    )
    assert delegated_agent_tool_names([agent.tool], held) == {agent.tool.name()}
    assert agent.tool._execute_sync({"action": "list_platform_models"})["models"]
    with pytest.raises(ValueError, match="permission"):
        agent.tool._execute_sync(binding_input(agent))
    assert not agent.state.binds and not agent.state.commits
