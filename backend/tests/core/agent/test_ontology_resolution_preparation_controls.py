"""The agent's write side for preparing an entity-resolution run.

Two gaps are pinned here. First, ``configure_resolution`` used to expose seven
of a resolution contract's roughly twenty fields, so an agent could create a
contract but not the blocking config, cannot-link rules, survivorship policy, or
application policy that decide whether the run does anything useful. Second,
reconciling entity embeddings was CLI-only, so nothing inside the product could
prepare the ANN lane a probabilistic run depends on.

The registry test is not decoration: a mutating action registered without both
``mutation_kind()`` and ``preview()`` raises at startup and kills the whole
agent run, which is exactly what a new action set risks.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.core.agent.registry import ToolRegistry
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entity_embedding_reconcile import (
    EMBEDDING_RECONCILE_CANCELLED,
    EMBEDDING_RECONCILE_QUEUED,
    EMBEDDING_RECONCILE_RUNNING,
    EMBEDDING_RECONCILE_SUCCEEDED,
    EntityEmbeddingReconcileRun,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
    execute_embedding_reconcile,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.unit


def _run(tool: OntologyWorkspaceControlTool, payload: dict[str, Any]) -> Any:
    return asyncio.run(tool.execute(payload))


@pytest.fixture
def encoder_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment encoder, so contracts are not refused as SQL-only."""

    monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL", "encoder-test")
    monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL_VERSION", "encoder-test-v1")


@pytest.fixture
def control_tool(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> OntologyWorkspaceControlTool:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ontology Studio",
        created_by=admin_user.id,
    )
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Resolution preparation test",
    )
    db_session.add(workspace)
    db_session.add(conversation)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            properties=[{"name": "date_of_birth", "type": "text"}],
        )
    )
    db_session.commit()
    db_session.refresh(workspace)
    db_session.refresh(conversation)
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=admin_user.id,
        )
    )
    return tool


# ----------------------------------------------------------------------
# Registration


def test_control_tool_registers_with_the_permission_contract(
    control_tool: OntologyWorkspaceControlTool,
) -> None:
    """Registration is where a missing mutation_kind/preview kills the run."""

    registry = ToolRegistry()
    registry.register_control("ontology", control_tool)

    for action in (
        "reconcile_entity_embeddings",
        "cancel_embedding_reconcile",
        "configure_resolution",
    ):
        assert control_tool.mutation_kind({"action": action}) == "ontology_run_control"
        assert control_tool.preview({"action": action}) is not None
    # The status poll must stay a read, or the loop prompts an operator for it.
    assert control_tool.mutation_kind({"action": "list_embedding_reconcile_runs"}) == "read"

    actions = set(control_tool.schema()["parameters"]["properties"]["action"]["enum"])
    assert {
        "reconcile_entity_embeddings",
        "list_embedding_reconcile_runs",
        "cancel_embedding_reconcile",
    }.issubset(actions)
    # Project-resolution state resets stay HTTP-only.
    assert "restart_project_from_source" not in actions


# ----------------------------------------------------------------------
# configure_resolution


def test_configure_resolution_persists_the_fields_a_run_depends_on(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    encoder_env: None,
) -> None:
    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
            "splink_blocking_config": {
                "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
                "embedding_model_version": "encoder-test-v1",
                "embedding_top_k": 40,
                "embedding_max_distance": 0.3,
                "max_block_size": 900,
                "max_candidate_pairs": 250_000,
            },
            "cannot_link_rules": [{"property": "date_of_birth", "kind": "conflicting_values"}],
            "survivorship_policy": {"date_of_birth": "most_recent"},
            "metadata_json": {"application_policy": "auto_apply_all_schema_valid_m3_decisions"},
        },
    )
    assert "error" not in result, result

    row = db_session.exec(
        select(EntityResolutionContract).where(
            EntityResolutionContract.entity_type_name == "person"
        )
    ).one()
    assert row.splink_blocking_config["embedding_top_k"] == 40
    assert row.splink_blocking_config["embedding_max_distance"] == 0.3
    assert row.splink_blocking_config["max_block_size"] == 900
    assert row.splink_blocking_config["max_candidate_pairs"] == 250_000
    assert "embedding_ann" in row.splink_blocking_config["blocking_rules"]
    assert row.cannot_link_rules == [{"property": "date_of_birth", "kind": "conflicting_values"}]
    assert row.survivorship_policy == {"date_of_birth": "most_recent"}
    assert row.metadata_json["application_policy"] == "auto_apply_all_schema_valid_m3_decisions"
    # The agent gets the same fields back, so it can verify what it configured.
    assert result["application_policy"] == "auto_apply_all_schema_valid_m3_decisions"
    assert result["cannot_link_rules"] == row.cannot_link_rules


def test_configure_resolution_refuses_an_invalid_blocking_config(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    encoder_env: None,
) -> None:
    """Same validator, same message as the admin contract-create route."""

    from backend.modules.ontology.identity_resolution import (
        InvalidResolutionContractError,
        validate_blocking_config,
    )

    bad = {
        "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
        "embedding_model_version": "encoder-test-v1",
        "embedding_top_k": 9_000,
    }
    with pytest.raises(InvalidResolutionContractError) as expected:
        validate_blocking_config(bad)

    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
            "splink_blocking_config": bad,
        },
    )
    assert result["error"] == str(expected.value)
    assert db_session.exec(select(EntityResolutionContract)).all() == []


def test_configure_resolution_omitted_fields_keep_service_defaults(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    encoder_env: None,
) -> None:
    """Not sending a field must not clear it to an empty object."""

    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
        },
    )
    assert "error" not in result, result
    row = db_session.exec(select(EntityResolutionContract)).one()
    # The semantic lane is injected from the deployment encoder rather than
    # persisted as a silently SQL-only config.
    assert "embedding_ann" in row.splink_blocking_config["blocking_rules"]
    assert row.candidate_storage_policy != {}
    assert row.cluster_validation_policy != {}
    assert row.metadata_json.get("resolution_profile")


def _admin_contract_with_endpoint(
    db_session: Session,
    project: Project,
) -> EntityResolutionContract:
    """What a human project admin may configure through the REST route."""

    from backend.modules.ontology.identity_resolution.contract_admin import (
        create_resolution_contract,
    )

    row = create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        strategy="probabilistic_auto",
        splink_blocking_config={
            "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
            "embedding_model_version": "encoder-test-v1",
            "embedding_provider": "openai",
            "embedding_base_url": "https://embed.example.com/v1",
            "embedding_api_key_env": "LODGE_EMBED_API_KEY",
            "embedding_top_k": 10,
        },
    )
    db_session.commit()
    return row


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("embedding_base_url", "https://attacker.example.com/v1"),
        ("embedding_api_key_env", "OPENAI_API_KEY"),
        ("embedding_provider", "openai"),
        ("embedding_ann_backend", "remote"),
    ],
)
def test_configure_resolution_refuses_agent_authored_embedding_endpoints(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    encoder_env: None,
    key: str,
    value: str,
) -> None:
    """The endpoint and the credential are not agent-authored.

    The embedder POSTs every entity's rendered text to ``embedding_base_url``
    with ``os.environ[embedding_api_key_env]`` attached, and URL validation
    only refuses cloud-metadata hosts, so a prompt-injected agent that could
    write this pair would own an exfiltration channel.
    """

    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
            "splink_blocking_config": {
                "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
                "embedding_model_version": "encoder-test-v1",
                key: value,
            },
        },
    )

    assert key in result["error"]
    assert "deployment configuration" in result["error"]
    assert db_session.exec(select(EntityResolutionContract)).all() == []


def test_agent_tuning_does_not_wipe_an_admin_configured_endpoint(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    project: Project,
    encoder_env: None,
) -> None:
    """Carry-forward, not silent deletion, for the keys the agent cannot set."""

    _admin_contract_with_endpoint(db_session, project)

    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
            "splink_blocking_config": {
                "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
                "embedding_model_version": "encoder-test-v1",
                "embedding_top_k": 40,
            },
        },
    )
    assert "error" not in result, result

    row = db_session.exec(
        select(EntityResolutionContract)
        .where(EntityResolutionContract.enabled.is_(True))  # type: ignore[union-attr]
        .where(EntityResolutionContract.entity_type_name == "person")
    ).one()
    assert row.splink_blocking_config["embedding_base_url"] == "https://embed.example.com/v1"
    assert row.splink_blocking_config["embedding_api_key_env"] == "LODGE_EMBED_API_KEY"
    assert row.splink_blocking_config["embedding_provider"] == "openai"
    # The knob the agent actually asked for still took effect.
    assert row.splink_blocking_config["embedding_top_k"] == 40


def _admin_contract_with_tuning(
    db_session: Session,
    project: Project,
) -> EntityResolutionContract:
    """Blocking values an operator deliberately tuned in the UI."""

    from backend.modules.ontology.identity_resolution.contract_admin import (
        create_resolution_contract,
    )

    row = create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        strategy="probabilistic_auto",
        splink_blocking_config={
            "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
            "embedding_model_version": "encoder-test-v1",
            "embedding_top_k": 25,
            "embedding_max_distance": 0.21,
            "max_block_size": 900,
            "max_candidate_pairs": 250_000,
        },
    )
    db_session.commit()
    return row


def _active_person_contract(db_session: Session) -> EntityResolutionContract:
    return db_session.exec(
        select(EntityResolutionContract)
        .where(EntityResolutionContract.enabled.is_(True))  # type: ignore[union-attr]
        .where(EntityResolutionContract.entity_type_name == "person")
    ).one()


def test_configure_resolution_keeps_blocking_keys_the_agent_did_not_send(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    project: Project,
    encoder_env: None,
) -> None:
    """A partial blocking edit changes the keys it names and nothing else.

    Blocking values are operator policy: ``max_block_size`` decides which
    duplicate-name groups generate candidates at all. An agent tuning the
    semantic distance must not reset the ceiling an operator chose back to the
    service default.
    """

    _admin_contract_with_tuning(db_session, project)

    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
            "splink_blocking_config": {"embedding_max_distance": 0.28},
        },
    )
    assert "error" not in result, result

    blocking = _active_person_contract(db_session).splink_blocking_config
    assert blocking["embedding_max_distance"] == 0.28
    assert blocking["max_block_size"] == 900
    assert blocking["max_candidate_pairs"] == 250_000
    assert blocking["embedding_top_k"] == 25
    assert "embedding_ann" in blocking["blocking_rules"]


def test_configure_resolution_blocking_edit_keeps_every_other_policy_field(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    project: Project,
    encoder_env: None,
) -> None:
    """A blocking tweak states one field and must change exactly that field.

    The same silent-loss bug as the blocking config, on the fields around it:
    the action restated a default for every argument the agent had not sent, so
    tuning one knob reset the review mode to manual, dropped the auto-apply gate
    to 0.0, and wiped the identifier namespaces an operator had configured.
    """

    from backend.modules.ontology.identity_resolution.contract_admin import (
        create_resolution_contract,
    )

    create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        strategy="probabilistic_auto",
        hard_identifier_namespaces=["orcid"],
        weak_identifier_namespaces=["url"],
        review_mode="llm",
        auto_apply_confidence=0.9,
        qa_sample_size=42,
        splink_blocking_config={
            "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
            "embedding_model_version": "encoder-test-v1",
            "embedding_top_k": 25,
        },
    )
    db_session.commit()

    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "splink_blocking_config": {"embedding_top_k": 40},
        },
    )
    assert "error" not in result, result

    row = _active_person_contract(db_session)
    assert row.splink_blocking_config["embedding_top_k"] == 40
    assert row.review_mode == "llm"
    assert row.auto_apply_confidence == pytest.approx(0.9)
    assert row.hard_identifier_namespaces == ["orcid"]
    assert row.weak_identifier_namespaces == ["url"]
    assert row.qa_sample_size == 42
    assert row.strategy == "probabilistic_auto"


def test_configure_resolution_without_blocking_config_leaves_it_untouched(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    project: Project,
    encoder_env: None,
) -> None:
    """An unrelated contract edit must not reset blocking to the defaults.

    ``create_resolution_contract`` carries the blocking config in force forward
    when the caller states none, and the action forwards only what the agent
    sent, so an edit about the review mode cannot mint the next version with
    only the injected semantic lane and drop every value an operator set.
    """

    _admin_contract_with_tuning(db_session, project)

    result = _run(
        control_tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
            "review_mode": "llm",
        },
    )
    assert "error" not in result, result

    row = _active_person_contract(db_session)
    assert row.review_mode == "llm"
    assert row.splink_blocking_config["max_block_size"] == 900
    assert row.splink_blocking_config["max_candidate_pairs"] == 250_000
    assert row.splink_blocking_config["embedding_max_distance"] == 0.21
    assert row.splink_blocking_config["embedding_top_k"] == 25


# ----------------------------------------------------------------------
# Embedding reconcile


def test_reconcile_queues_one_job_and_refuses_a_duplicate(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: enqueued.append(run_id),
    )

    first = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    assert "error" not in first, first
    assert first["run"]["status"] == EMBEDDING_RECONCILE_QUEUED
    assert first["_provenance"]["emitted"] is True
    assert enqueued == [uuid.UUID(first["run"]["id"])]

    second = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    assert "already queued" in second["error"]
    assert len(db_session.exec(select(EntityEmbeddingReconcileRun)).all()) == 1

    listing = _run(control_tool, {"action": "list_embedding_reconcile_runs"})
    assert listing["count"] == 1
    assert listing["runs"][0]["id"] == first["run"]["id"]


def test_cancel_stops_a_queued_reconcile(
    control_tool: OntologyWorkspaceControlTool,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: None,
    )
    queued = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    run_id = queued["run"]["id"]

    cancelled = _run(
        control_tool,
        {"action": "cancel_embedding_reconcile", "run_id": run_id},
    )
    assert "error" not in cancelled, cancelled
    assert cancelled["run"]["status"] == EMBEDDING_RECONCILE_CANCELLED
    assert cancelled["run"]["progress"]["stage"] == "cancelled"

    again = _run(
        control_tool,
        {"action": "cancel_embedding_reconcile", "run_id": run_id},
    )
    assert "cannot be cancelled" in again["error"]

    missing = _run(
        control_tool,
        {"action": "cancel_embedding_reconcile", "run_id": str(uuid.uuid4())},
    )
    assert "not found" in missing["error"]


def test_worker_reports_progress_and_results(
    control_tool: OntologyWorkspaceControlTool,
    session_factory,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: None,
    )
    queued = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    run_id = uuid.UUID(queued["run"]["id"])

    def fake_reconcile(
        session,
        *,
        project_id,
        tenant_id=None,
        actor_id=None,
        requester_authority=None,
        batch_checkpoint=None,
        on_contract_start=None,
        on_contract_complete=None,
    ):
        assert project_id == project.id
        on_contract_start("person", 0, 2)
        batch_checkpoint()
        on_contract_complete("person", {"entities": 12, "embedded": 5, "skipped": 7})
        on_contract_start("organization", 1, 2)
        on_contract_complete("organization", None)
        return {"person": {"entities": 12, "embedded": 5, "skipped": 7}}

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.reconcile_project_entity_embeddings",
        fake_reconcile,
    )

    execute_embedding_reconcile(run_id=run_id, session_factory=session_factory)

    db_session.expire_all()
    row = db_session.get(EntityEmbeddingReconcileRun, run_id)
    assert row.status == EMBEDDING_RECONCILE_SUCCEEDED
    assert row.progress["stage"] == "succeeded"
    assert row.progress["contracts_completed"] == 2
    assert row.results == {"person": {"entities": 12, "embedded": 5, "skipped": 7}}
    assert row.started_at is not None and row.completed_at is not None


def test_worker_stops_mid_run_when_cancel_is_requested(
    control_tool: OntologyWorkspaceControlTool,
    session_factory,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: None,
    )
    queued = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    run_id = uuid.UUID(queued["run"]["id"])

    def fake_reconcile(
        session,
        *,
        project_id,
        tenant_id=None,
        actor_id=None,
        requester_authority=None,
        batch_checkpoint=None,
        on_contract_start=None,
        on_contract_complete=None,
    ):
        on_contract_start("person", 0, 2)
        on_contract_complete("person", {"entities": 3, "embedded": 3, "skipped": 0})
        # The operator cancels while the first object type is done and the
        # second has not started; the next checkpoint must abort the job.
        _run(
            control_tool,
            {"action": "cancel_embedding_reconcile", "run_id": str(run_id)},
        )
        on_contract_start("organization", 1, 2)
        pytest.fail("the reconcile continued past a requested cancel")

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.reconcile_project_entity_embeddings",
        fake_reconcile,
    )

    execute_embedding_reconcile(run_id=run_id, session_factory=session_factory)

    db_session.expire_all()
    row = db_session.get(EntityEmbeddingReconcileRun, run_id)
    assert row.status == EMBEDDING_RECONCILE_CANCELLED
    assert row.progress["stage"] == "cancelled"
    assert row.progress["contracts_completed"] == 1
    # Work already done is still reported rather than thrown away.
    assert row.results == {"person": {"entities": 3, "embedded": 3, "skipped": 0}}


def test_worker_declines_a_run_cancelled_before_it_started(
    control_tool: OntologyWorkspaceControlTool,
    session_factory,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: None,
    )
    queued = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    run_id = uuid.UUID(queued["run"]["id"])
    _run(control_tool, {"action": "cancel_embedding_reconcile", "run_id": str(run_id)})

    def fail_reconcile(*args: Any, **kwargs: Any):
        pytest.fail("a cancelled reconcile must never start embedding")

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.reconcile_project_entity_embeddings",
        fail_reconcile,
    )

    execute_embedding_reconcile(run_id=run_id, session_factory=session_factory)

    db_session.expire_all()
    row = db_session.get(EntityEmbeddingReconcileRun, run_id)
    assert row.status == EMBEDDING_RECONCILE_CANCELLED
    assert row.started_at is None


def test_worker_marks_a_failure_on_the_row(
    control_tool: OntologyWorkspaceControlTool,
    session_factory,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: None,
    )
    queued = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    run_id = uuid.UUID(queued["run"]["id"])

    def boom(*args: Any, **kwargs: Any):
        raise RuntimeError("the encoder is unreachable")

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.reconcile_project_entity_embeddings",
        boom,
    )

    with pytest.raises(RuntimeError):
        execute_embedding_reconcile(run_id=run_id, session_factory=session_factory)

    db_session.expire_all()
    row = db_session.get(EntityEmbeddingReconcileRun, run_id)
    assert row.status == "failed"
    assert row.error == "the encoder is unreachable"
    assert row.progress["stage"] == "failed"


def test_worker_redacts_the_failure_it_persists(
    control_tool: OntologyWorkspaceControlTool,
    session_factory,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``error`` is returned verbatim by two HTTP routes and the agent tool.

    Provider failures routinely echo the endpoint, a partial credential, and
    the failing statement, so this row gets the same redaction a resolution
    run's ``error_text`` gets.
    """

    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: None,
    )
    queued = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    run_id = uuid.UUID(queued["run"]["id"])

    def boom(*args: Any, **kwargs: Any):
        raise RuntimeError(
            "embed POST failed key=AKIAIOSFODNN7EXAMPLE "
            "dsn=postgresql://lodge:hunter2@db.internal/lodge\n"
            "LINE 1: SELECT canonical_name FROM entities\n"
            "        ^"
        )

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.reconcile_project_entity_embeddings",
        boom,
    )

    with pytest.raises(RuntimeError):
        execute_embedding_reconcile(run_id=run_id, session_factory=session_factory)

    db_session.expire_all()
    row = db_session.get(EntityEmbeddingReconcileRun, run_id)
    assert row.error is not None
    assert "AKIAIOSFODNN7EXAMPLE" not in row.error
    assert "hunter2" not in row.error
    assert "LINE 1:" not in row.error
    # Still an operator-readable failure, not an opaque blank.
    assert "embed POST failed" in row.error
    assert (
        row.error
        == _run(control_tool, {"action": "list_embedding_reconcile_runs"})["runs"][0]["error"]
    )


def test_a_second_worker_message_does_not_start_a_second_pass(
    control_tool: OntologyWorkspaceControlTool,
    session_factory,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.entity_embedding_reconcile.enqueue_entity_embedding_reconcile",
        lambda *, run_id, project_branch_id=None: None,
    )
    queued = _run(control_tool, {"action": "reconcile_entity_embeddings"})
    run_id = uuid.UUID(queued["run"]["id"])
    with session_factory() as session:
        row = session.get(EntityEmbeddingReconcileRun, run_id)
        row.status = EMBEDDING_RECONCILE_RUNNING
        session.add(row)
        session.commit()

    def fail_reconcile(*args: Any, **kwargs: Any):
        pytest.fail("a duplicate message must not re-embed the project")

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.reconcile_project_entity_embeddings",
        fail_reconcile,
    )

    execute_embedding_reconcile(run_id=run_id, session_factory=session_factory)


def test_reconcile_walks_every_ann_contract_with_checkpoints(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service loop reports each object type and honours the checkpoint."""

    from backend.modules.ontology.identity_resolution.candidates import (
        embedding_reconciliation,
    )

    for name in ("person", "organization"):
        db_session.add(
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=name,
                version=1,
                enabled=True,
                strategy="probabilistic_auto",
                splink_blocking_config={"blocking_rules": ["embedding_ann"]},
            )
        )
    db_session.commit()

    seen: list[tuple[str, int, int]] = []
    checkpoints: list[str] = []

    def fake_refresh(
        session,
        *,
        tenant_id,
        project_id,
        contract,
        batch_checkpoint=None,
        actor_id=None,
        requester_authority=None,
    ):
        assert batch_checkpoint is not None
        batch_checkpoint()
        checkpoints.append(contract.entity_type_name)
        return {"entities": 1, "embedded": 1, "skipped": 0, "removed": 0}

    monkeypatch.setattr(
        embedding_reconciliation, "refresh_contract_entity_embeddings", fake_refresh
    )

    results = embedding_reconciliation.reconcile_project_entity_embeddings(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        batch_checkpoint=lambda: None,
        on_contract_start=lambda name, index, total: seen.append((name, index, total)),
    )

    assert seen == [("organization", 0, 2), ("person", 1, 2)]
    assert checkpoints == ["organization", "person"]
    assert set(results) == {"organization", "person"}
