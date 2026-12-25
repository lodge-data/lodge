"""A signup's starting use case: copied after provisioning, first runs started once.

A pipeline without an AI step runs as soon as the copy commits. A pipeline
with one, and the search vectors of copied documents, wait (``awaiting_ai``)
until the organization connects both its chat and its embedding model, then
``start_ai_pipelines_when_ready`` starts them once.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.settings.tenant_store import set_tenant_override
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.metering.customer_ai_setup import ai_setup_complete
from backend.modules.tenants.self_serve_managed import accept_and_provision
from backend.modules.tenants.self_serve_provision import provision_organization
from backend.modules.tenants.self_serve_use_cases import (
    STATUS_APPLIED,
    STATUS_AWAITING_AI,
    STATUS_FAILED,
    STATUS_PENDING,
    _start_first_runs,
    apply_pending_use_cases,
    list_use_cases,
    organization_ai_connected,
    queue_starting_use_case,
    start_ai_pipelines_when_ready,
)
from backend.tests.support.definition_copy_readback import (
    definition_counts,
    project_rows,
)
from backend.tests.support.definition_copy_world import (
    EXPECTED_CREATED,
    ONTOLOGY_PIPELINE,
    SCORING_PIPELINE,
    TemplateWorld,
    build_template,
    make_org,
)
from backend.tests.support.self_serve_signup import (
    ACCEPTING_ADMIN_EMAIL,
    ACCEPTING_ADMIN_ID,
    configure_self_serve_signup,
    legacy_verified_request,
    register_accepting_admin,
    request_signup,
)
from backend.tests.support.template_data_world import add_template_data

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

USE_CASE = "supplier_watch"
FIRST_RUN_SERVICE = "self_serve_use_case"


@pytest.fixture(autouse=True)
def _self_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)


@pytest.fixture
def offers(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Every pipeline run offered to the worker after its transaction committed."""
    offered: list[dict] = []
    monkeypatch.setattr(
        "backend.workers.managed_pipelines.enqueue_managed_pipeline_advance",
        lambda **kwargs: offered.append(kwargs),
    )
    return offered


@pytest.fixture
def template(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> TemplateWorld:
    world = build_template(db_session, make_org(db_session, "Template"))
    db_session.commit()
    monkeypatch.setattr(settings, "self_serve_use_case_templates", {USE_CASE: world.org.project.id})
    return world


def _provisioned_signup(db_session: Session) -> SelfServeSignup:
    """A signup that chose the use case, provisioned and queued as signup does."""
    signup, _token = request_signup(
        db_session,
        email=f"alex-{uuid.uuid4().hex[:8]}@northstar.example",
        starting_use_case=USE_CASE,
    )
    provision_organization(db_session, signup, managed=True)
    queue_starting_use_case(db_session, signup)
    db_session.commit()
    db_session.refresh(signup)
    return signup


def _connect_ai(db_session: Session, tenant_id: uuid.UUID) -> None:
    with tenant_scope(tenant_id):
        set_tenant_override(db_session, tenant_id, "agent_model", "openai:gpt-4.1")
        set_tenant_override(
            db_session, tenant_id, "openai_embedding_model", "openai:text-embedding-3-small"
        )
        set_tenant_override(db_session, tenant_id, "provider_openai_api_key", "sk-test-customer")
    db_session.commit()


def _project(db_session: Session, signup: SelfServeSignup) -> Project:
    with tenant_scope(signup.tenant_id):
        project = db_session.get(Project, signup.project_id)
    assert project is not None
    return project


def _pipelines(db_session: Session, signup: SelfServeSignup) -> dict[str, uuid.UUID]:
    with tenant_scope(signup.tenant_id):
        rows = project_rows(db_session, ManagedPipelineDefinition, signup.project_id)
    return {row.name: row.id for row in rows}


def _first_runs(db_session: Session, signup: SelfServeSignup) -> list[ManagedPipelineRun]:
    with tenant_scope(signup.tenant_id):
        return list(
            db_session.exec(
                select(ManagedPipelineRun)
                .where(ManagedPipelineRun.project_id == signup.project_id)
                .where(ManagedPipelineRun.service_identity == FIRST_RUN_SERVICE)
            ).all()
        )


def _first_run_pipelines(db_session: Session, signup: SelfServeSignup) -> list[str]:
    names = {value: key for key, value in _pipelines(db_session, signup).items()}
    return sorted(names[run.definition_id] for run in _first_runs(db_session, signup))


def _status(db_session: Session, signup: SelfServeSignup) -> tuple[str | None, str | None]:
    with tenant_scope(None):
        db_session.refresh(signup)
    return signup.starting_use_case_status, signup.starting_use_case_error


def test_the_template_is_offered_and_choosing_it_queues_the_copy(
    db_session: Session, template: TemplateWorld
) -> None:
    assert list_use_cases(db_session) == [
        {"key": USE_CASE, "name": "Template project", "description": "Template description"}
    ]

    signup = _provisioned_signup(db_session)

    assert signup.starting_use_case == USE_CASE
    assert _status(db_session, signup) == (STATUS_PENDING, None)
    assert not any(definition_counts(db_session, _project(db_session, signup)).values())


def test_a_non_ai_pipeline_runs_at_once_and_an_ai_pipeline_waits_for_the_customers_ai(
    db_session: Session, template: TemplateWorld, offers: list[dict]
) -> None:
    signup = _provisioned_signup(db_session)

    counts = apply_pending_use_cases(db_session)

    assert counts == {"claimed": 1, "applied": 0, "awaiting_ai": 1, "failed": 0, "skipped": 0}
    assert _status(db_session, signup) == (STATUS_AWAITING_AI, None)
    project = _project(db_session, signup)
    assert {
        kind: count for kind, count in definition_counts(db_session, project).items() if count
    } == EXPECTED_CREATED
    pipelines = _pipelines(db_session, signup)
    assert _first_run_pipelines(db_session, signup) == [SCORING_PIPELINE]
    [scoring_run] = _first_runs(db_session, signup)
    assert scoring_run.run_key == f"{pipelines[SCORING_PIPELINE]}:use_case_first_run"
    assert scoring_run.actor_id == signup.user_id
    assert [offer["run_id"] for offer in offers] == [scoring_run.id]

    # Not connected yet: the AI pipeline keeps waiting.
    assert organization_ai_connected(db_session, signup.tenant_id) is False
    waiting = start_ai_pipelines_when_ready(db_session)
    assert waiting == {"checked": 1, "started_runs": 0, "applied": 0, "waiting": 1, "failed": 0}
    assert _status(db_session, signup) == (STATUS_AWAITING_AI, None)
    assert _first_run_pipelines(db_session, signup) == [SCORING_PIPELINE]

    # Only the chat model connected is not enough.
    with tenant_scope(signup.tenant_id):
        set_tenant_override(db_session, signup.tenant_id, "agent_model", "openai:gpt-4.1")
        set_tenant_override(
            db_session, signup.tenant_id, "provider_openai_api_key", "sk-test-customer"
        )
    db_session.commit()
    with tenant_scope(signup.tenant_id):
        assert ai_setup_complete(db_session, signup.tenant_id) is False
    assert start_ai_pipelines_when_ready(db_session)["waiting"] == 1
    assert _first_run_pipelines(db_session, signup) == [SCORING_PIPELINE]

    _connect_ai(db_session, signup.tenant_id)
    with tenant_scope(signup.tenant_id):
        assert ai_setup_complete(db_session, signup.tenant_id) is True

    started = start_ai_pipelines_when_ready(db_session)

    assert started == {"checked": 1, "started_runs": 1, "applied": 1, "waiting": 0, "failed": 0}
    assert _status(db_session, signup) == (STATUS_APPLIED, None)
    assert _first_run_pipelines(db_session, signup) == [ONTOLOGY_PIPELINE, SCORING_PIPELINE]

    # A second pass finds nothing awaiting and starts nothing.
    again = start_ai_pipelines_when_ready(db_session)
    assert again == {"checked": 0, "started_runs": 0, "applied": 0, "waiting": 0, "failed": 0}
    assert len(_first_runs(db_session, signup)) == 2
    # The fixed first-run key refuses a second start even when asked directly.
    with tenant_scope(signup.tenant_id):
        assert (
            _start_first_runs(
                db_session,
                project=project,
                definition_ids=pipelines.values(),
                actor_id=signup.user_id,
            )
            == 0
        )
    assert len(_first_runs(db_session, signup)) == 2


def test_an_organization_with_ai_connected_starts_every_pipeline_at_once(
    db_session: Session, template: TemplateWorld, offers: list[dict]
) -> None:
    signup = _provisioned_signup(db_session)
    _connect_ai(db_session, signup.tenant_id)

    counts = apply_pending_use_cases(db_session)

    assert counts == {"claimed": 1, "applied": 1, "awaiting_ai": 0, "failed": 0, "skipped": 0}
    assert _status(db_session, signup) == (STATUS_APPLIED, None)
    assert _first_run_pipelines(db_session, signup) == [ONTOLOGY_PIPELINE, SCORING_PIPELINE]
    assert sorted(offer["run_id"] for offer in offers) == sorted(
        run.id for run in _first_runs(db_session, signup)
    )
    assert start_ai_pipelines_when_ready(db_session)["checked"] == 0


def test_a_requeued_use_case_finishes_the_existing_copy_instead_of_copying_again(
    db_session: Session, template: TemplateWorld, offers: list[dict]
) -> None:
    signup = _provisioned_signup(db_session)
    apply_pending_use_cases(db_session)
    project = _project(db_session, signup)
    after_first = definition_counts(db_session, project)
    pipelines_before = _pipelines(db_session, signup)
    with tenant_scope(None):
        signup.starting_use_case_status = STATUS_PENDING
        db_session.add(signup)
    db_session.commit()

    counts = apply_pending_use_cases(db_session)

    assert counts == {"claimed": 1, "applied": 0, "awaiting_ai": 1, "failed": 0, "skipped": 0}
    assert _status(db_session, signup) == (STATUS_AWAITING_AI, None)
    assert definition_counts(db_session, project) == after_first
    assert _pipelines(db_session, signup) == pipelines_before
    assert _first_run_pipelines(db_session, signup) == [SCORING_PIPELINE]


def test_a_use_case_whose_template_is_gone_fails_with_a_readable_error(
    db_session: Session, template: TemplateWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    signup = _provisioned_signup(db_session)
    monkeypatch.setattr(settings, "self_serve_use_case_templates", {})

    counts = apply_pending_use_cases(db_session)

    assert counts == {"claimed": 1, "applied": 0, "awaiting_ai": 0, "failed": 1, "skipped": 0}
    assert _status(db_session, signup) == (
        STATUS_FAILED,
        f"The starting use case {USE_CASE!r} is no longer offered.",
    )
    assert not any(definition_counts(db_session, _project(db_session, signup)).values())
    assert _first_runs(db_session, signup) == []
    assert apply_pending_use_cases(db_session)["claimed"] == 0


def test_an_operator_accepted_signup_queues_its_use_case(
    db_session: Session, template: TemplateWorld, offers: list[dict]
) -> None:
    signup = legacy_verified_request(
        db_session,
        email=f"managed-{uuid.uuid4().hex[:8]}@northstar.example",
        starting_use_case=USE_CASE,
    )
    register_accepting_admin(db_session)

    accept_and_provision(
        db_session,
        signup_id=signup.id,
        accepted_by_user_id=ACCEPTING_ADMIN_ID,
        accepted_by_email=ACCEPTING_ADMIN_EMAIL,
    )
    db_session.refresh(signup)
    assert signup.starting_use_case_status == STATUS_PENDING
    apply_pending_use_cases(db_session)

    db_session.refresh(signup)
    assert signup.starting_use_case_status == STATUS_AWAITING_AI
    counts = definition_counts(db_session, _project(db_session, signup))
    assert {kind: count for kind, count in counts.items() if count} == EXPECTED_CREATED


@pytest.fixture
def embedding_queue(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every document the signup queued for vectors."""
    queued: list[str] = []
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_vector_queue.enqueue_asset_execution",
        lambda _session, asset_key, *, partition_key, **_kwargs: (
            queued.append(partition_key) if asset_key == "document.vectors" else None
        ),
    )
    return queued


def test_a_template_with_data_copies_it_and_embeds_its_documents_once_ai_connects(
    db_session: Session,
    template: TemplateWorld,
    offers: list[dict],
    embedding_queue: list[str],
) -> None:
    add_template_data(db_session, template)
    db_session.commit()
    signup = _provisioned_signup(db_session)

    apply_pending_use_cases(db_session)

    assert _status(db_session, signup) == (STATUS_AWAITING_AI, None)
    with tenant_scope(signup.tenant_id):
        names = {row.canonical_name for row in project_rows(db_session, Entity, signup.project_id)}
        [document] = project_rows(db_session, Document, signup.project_id)
    assert names == {"Acme Metals", "Shipment 1"}
    assert document.processing_status == "pending_embedding"
    assert embedding_queue == []

    # A requeued signup gets the first copy's report back and still waits for the vectors.
    with tenant_scope(None):
        signup.starting_use_case_status = STATUS_PENDING
        db_session.add(signup)
    db_session.commit()
    apply_pending_use_cases(db_session)
    assert _status(db_session, signup) == (STATUS_AWAITING_AI, None)
    assert embedding_queue == []

    _connect_ai(db_session, signup.tenant_id)
    start_ai_pipelines_when_ready(db_session)

    assert _status(db_session, signup) == (STATUS_APPLIED, None)
    assert embedding_queue == [str(document.id)]


def test_an_organization_with_ai_connected_embeds_copied_documents_at_signup(
    db_session: Session,
    template: TemplateWorld,
    offers: list[dict],
    embedding_queue: list[str],
) -> None:
    add_template_data(db_session, template)
    db_session.commit()
    signup = _provisioned_signup(db_session)
    _connect_ai(db_session, signup.tenant_id)

    apply_pending_use_cases(db_session)

    assert _status(db_session, signup) == (STATUS_APPLIED, None)
    with tenant_scope(signup.tenant_id):
        [document] = project_rows(db_session, Document, signup.project_id)
    assert embedding_queue == [str(document.id)]
