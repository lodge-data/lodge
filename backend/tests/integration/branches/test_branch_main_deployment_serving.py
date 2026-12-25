"""A project branch infers against a Main deployment it inherits, in its own scope."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.modeling.serving import ModelDeployment, ModelInferenceRequest
from backend.models.projects.projects import Project
from backend.modules.modeling import inference
from backend.modules.modeling.deployments import (
    ModelDeploymentError,
    create_model_deployment,
    request_model_deployment_stop,
)
from backend.modules.modeling.serving_contracts import ModelDeploymentCreate
from backend.modules.modeling.serving_intents import deployment_usable, require_serving_intent
from backend.modules.ontology.identity_resolution.candidates import governed_scoring
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    require_contract_encoder,
)
from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
from backend.modules.ontology.identity_resolution.model_delegation import (
    read_contract_model_delegation,
)
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT
from backend.modules.ontology.identity_resolution.scorer_delegation import (
    read_contract_scorer_delegation,
)
from backend.modules.ontology.identity_resolution.scoring_models import (
    ReadyResolutionModel,
    resolution_model_metadata,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.branch_main_writes import new_branch
from backend.tests.support.entity_encoder_access import (
    model_requester,
    native_person,
    system_actor,
)
from backend.tests.support.model_serving_access import serving_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@contextmanager
def _branches(world, count):
    with Session(world.owner_engine) as owner:
        project = owner.get(Project, world.f.project)
        ids = [new_branch(owner, project).id for _ in range(count)]
    try:
        yield ids
    finally:
        with world.owner_engine.begin() as cleanup:
            for table, column in (
                ("model_inference_requests", "project_branch_id"),
                ("entity_resolution_contracts", "project_branch_id"),
                ("project_branch_changes", "branch_id"),
                ("model_assets", "project_branch_id"),
            ):
                cleanup.execute(
                    text(f"DELETE FROM {table} WHERE {column} = ANY(:ids)"), {"ids": ids}
                )
            cleanup.execute(text("DELETE FROM project_branches WHERE id = ANY(:ids)"), {"ids": ids})


def _branch_contract(world, person, branch, **fields):
    with (
        native_person(person.id, caller=person.caller),
        Session(world.owner_engine) as owner,
        selected_branch_scope(branch),
    ):
        contract = supersede_contract(
            owner,
            tenant_id=world.f.tenant,
            project_id=world.f.project,
            entity_type_name=f"branch-main-model-{uuid.uuid4().hex[:8]}",
            current=None,
            strategy="probabilistic_auto",
            created_by=person.id,
            updated_by=person.id,
            **fields,
        )
        owner.commit()
        owner.refresh(contract)
        owner.expunge(contract)
    return contract


@pytest.fixture
def branch_m3(world, monkeypatch):
    monkeypatch.setattr(settings, "deployment_plan", "enterprise")
    with (
        serving_case(
            world, monkeypatch, managed=True, retain_training_source=True, role="resolution_scorer"
        ) as case,
        model_requester(world, case) as person,
        _branches(world, 2) as (branch, other_branch),
    ):
        with Session(world.owner_engine) as owner:
            model_name = owner.get(ModelAsset, case.model).name
        metadata = resolution_model_metadata(
            ReadyResolutionModel(
                case.model,
                model_name,
                7,
                "m3-test",
                case.version,
                case.deployment,
                person.card,
                True,
            )
        )
        calls = []

        class Client:
            def __init__(self, _config):
                pass

            def predict(self, **kwargs):
                body = kwargs["payload"]
                calls.append(body)
                return {
                    "request_id": body["request_id"],
                    "deployment_id": str(case.deployment),
                    "model_version_id": str(case.version),
                    "predictions": [
                        {"outcome": DISTINCT, "confidence": 0.99} for _ in body["rows"]
                    ],
                    "telemetry": {
                        "cold_start": False,
                        "model_load_ms": 0,
                        "inference_ms": 1,
                        "governed_pair_schema": "identity_evidence_v1",
                    },
                }, "branch-main-provider"

        monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)
        yield SimpleNamespace(
            world=world,
            case=case,
            person=person,
            metadata=metadata,
            branch=branch,
            other_branch=other_branch,
            calls=calls,
        )


def _requests(f):
    with Session(f.world.owner_engine) as owner:
        return owner.exec(
            select(ModelInferenceRequest)
            .where(ModelInferenceRequest.model_id == f.case.model)
            .execution_options(include_all_project_branches=True)
        ).all()


def _receiver(session, *, kind, subject_id, tenant, branch, actor, command="require"):
    """Call the database receiver directly with a correctly signed proof."""
    with tenant_scope(tenant):
        proof, signature = sign_auth_assertion(
            "lodge-db:model-serving-intent",
            {
                "command": command,
                "kind": kind,
                "id": str(subject_id),
                "actor": str(actor),
                "reader_kind": "user",
                "worker": False,
                "tenant": str(tenant),
                "branch": str(branch) if branch else None,
                "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
                "backend": session.scalar(text("SELECT pg_backend_pid()")),
                "data_sha256": None,
            },
        )
    return session.scalar(
        text("SELECT lodge_model_serving_intent(:p,:s,NULL)"), {"p": proof, "s": signature}
    )


def _refused_by_receiver(f, **proof):
    with Session(f.world.owner_engine) as owner:
        with pytest.raises(DBAPIError, match="Serving intent scope changed"):
            _receiver(owner, tenant=f.world.f.tenant, actor=f.person.id, **proof)


def test_branch_contract_saves_and_mints_the_m3_delegation(branch_m3):
    f = branch_m3
    contract = _branch_contract(f.world, f.person, f.branch, metadata_json=f.metadata)
    assert contract.project_branch_id == f.branch
    receipt = read_contract_scorer_delegation(contract)
    assert receipt is not None
    assert receipt["actor_id"] == str(f.person.id)
    assert receipt["project_branch_id"] == str(f.branch)


def test_branch_worker_run_scores_in_its_own_scope(branch_m3, monkeypatch):
    f = branch_m3
    contract = _branch_contract(f.world, f.person, f.branch, metadata_json=f.metadata)
    with (
        system_actor(monkeypatch, f.world),
        Session(f.world.owner_engine) as owner,
        selected_branch_scope(f.branch),
    ):
        score = governed_scoring.configured_model_batch_scorer(
            owner,
            contract=owner.get(EntityResolutionContract, contract.id),
            model_identity="m3-branch",
        )
        assert score([["Acme", "Acme Inc", "same domain"]]) == [
            {"outcome": DISTINCT, "confidence": 0.99}
        ]
    [request] = _requests(f)
    assert (request.project_branch_id, request.deployment_id, request.status) == (
        f.branch,
        f.case.deployment,
        "succeeded",
    )
    assert request.requested_by == f.person.id and len(f.calls) == 1
    with Session(f.world.owner_engine) as owner:
        deployment = owner.get(ModelDeployment, f.case.deployment)
        intent_branch = owner.scalar(
            text(
                "SELECT branch_id FROM lodge_private.model_serving_intents "
                "WHERE subject_kind='inference' AND subject_id=:id"
            ),
            {"id": request.id},
        )
    # The Main deployment stays Main's; only its meter counts the branch's use.
    assert deployment.project_branch_id is None
    assert request.accrued_cost_microusd > 0
    assert deployment.accrued_cost_microusd == request.accrued_cost_microusd
    assert intent_branch == f.branch

    # The branch reads its own request and result.
    with (
        native_person(f.person.id, caller=f.person.caller),
        Session(f.world.owner_engine) as session,
        selected_branch_scope(f.branch),
    ):
        assert visible_scoped_row_or_none(session, ModelInferenceRequest, request.id) is not None
        require_serving_intent(session, request)

    # Main and another branch can neither see nor admit the branch's request.
    for scope in (None, f.other_branch):
        with (
            native_person(f.person.id, caller=f.person.caller),
            Session(f.world.owner_engine) as session,
            selected_branch_scope(scope),
        ):
            assert visible_scoped_row_or_none(session, ModelInferenceRequest, request.id) is None
            with pytest.raises(HTTPException) as denied:
                require_serving_intent(session, request)
            assert denied.value.status_code == 404
        _refused_by_receiver(f, kind="inference", subject_id=request.id, branch=scope)


def test_idempotency_keys_belong_to_each_scope(branch_m3):
    f = branch_m3
    admitted = {}
    for scope in (None, f.branch):
        with (
            native_person(f.person.id, caller=f.person.caller),
            Session(f.world.engine) as session,
            selected_branch_scope(scope),
        ):
            admission = inference.admit_inference(
                session,
                deployment_id=f.case.deployment,
                actor_id=f.person.id,
                idempotency_key="shared-client-key",
                rows=[{"left_text": "Acme", "right_text": "Acme Inc"}],
            )
            session.commit()
            assert admission.replay is None
            admitted[scope] = admission.request_id
    assert admitted[None] != admitted[f.branch]
    assert {row.id: row.project_branch_id for row in _requests(f)} == {
        admitted[None]: None,
        admitted[f.branch]: f.branch,
    }


def test_receiver_admits_only_an_inheriting_branch_to_check_a_main_deployment(branch_m3):
    f = branch_m3
    deployment = {"kind": "deployment", "subject_id": f.case.deployment}
    # A branch of no project, and any command but ``require``, keep exact scope.
    _refused_by_receiver(f, branch=uuid.uuid4(), **deployment)
    for command in ("register", "actor", "protect"):
        _refused_by_receiver(f, branch=f.branch, command=command, **deployment)
    # A branch that took its own copy of the model no longer inherits Main's.
    with Session(f.world.owner_engine) as owner, selected_branch_scope(f.other_branch):
        model = owner.get(ModelAsset, f.case.model)
        ensure_working_copy(owner, model, resource_kind="model", display_name=model.name)
        owner.commit()
    _refused_by_receiver(f, branch=f.other_branch, **deployment)
    with _foreign_and_archived_branches(f) as (foreign, archived):
        _refused_by_receiver(f, branch=foreign, **deployment)
        _refused_by_receiver(f, branch=archived, **deployment)
        with (
            native_person(f.person.id, caller=f.person.caller),
            Session(f.world.owner_engine) as session,
        ):
            main_deployment = session.get(ModelDeployment, f.case.deployment)
            assert deployment_usable(session, main_deployment, f.branch)
            for refused in (f.other_branch, foreign, archived, uuid.uuid4()):
                assert not deployment_usable(session, main_deployment, refused)


@contextmanager
def _foreign_and_archived_branches(f):
    """A branch of another project in the same tenant, and an archived branch."""
    with Session(f.world.owner_engine) as owner:
        home = owner.get(Project, f.world.f.project)
        other = Project(
            id=uuid.uuid4(), tenant_id=home.tenant_id, name="Other project", owner_id=home.owner_id
        )
        owner.add(other)
        owner.commit()
        other_id = other.id
        foreign = new_branch(owner, other).id
        archived = new_branch(owner, home)
        archived.status = "archived"
        owner.add(archived)
        owner.commit()
        archived_id = archived.id
    try:
        yield foreign, archived_id
    finally:
        with f.world.owner_engine.begin() as cleanup:
            cleanup.execute(
                text("DELETE FROM project_branches WHERE id = ANY(:ids)"),
                {"ids": [foreign, archived_id]},
            )
            cleanup.execute(text("DELETE FROM projects WHERE id = :id"), {"id": other_id})


def test_branch_cannot_change_a_main_deployment_lifecycle(branch_m3):
    f = branch_m3
    with Session(f.world.owner_engine) as session, selected_branch_scope(f.branch):
        deployment = session.get(ModelDeployment, f.case.deployment)
        with pytest.raises(ModelDeploymentError) as refused:
            request_model_deployment_stop(session, deployment=deployment, actor_id=f.person.id)
        assert refused.value.status_code == 409
        with pytest.raises(ModelDeploymentError) as refused:
            create_model_deployment(
                session,
                model=session.get(ModelAsset, f.case.model),
                actor_id=f.person.id,
                body=ModelDeploymentCreate(channel="production"),
            )
        assert refused.value.code == "deployment_owned_by_another_scope"
        session.rollback()
    with Session(f.world.owner_engine) as owner:
        assert owner.get(ModelDeployment, f.case.deployment).status == "ready"


def test_branch_owned_deployment_stays_with_its_branch(branch_m3):
    f = branch_m3
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text("UPDATE model_deployments SET project_branch_id=:branch WHERE id=:id"),
            {"branch": f.branch, "id": f.case.deployment},
        )
        owner.commit()
    try:
        _assert_unusable_outside_its_branch(f)
    finally:
        with Session(f.world.owner_engine) as owner:
            owner.execute(
                text("UPDATE model_deployments SET project_branch_id=NULL WHERE id=:id"),
                {"id": f.case.deployment},
            )
            owner.commit()
    assert _requests(f) == []


def _assert_unusable_outside_its_branch(f):
    for scope in (None, f.other_branch):
        with (
            native_person(f.person.id, caller=f.person.caller),
            Session(f.world.owner_engine) as session,
            selected_branch_scope(scope),
        ):
            deployment = session.exec(
                select(ModelDeployment)
                .where(ModelDeployment.id == f.case.deployment)
                .execution_options(include_all_project_branches=True)
            ).one()
            assert not deployment_usable(session, deployment, scope)
            with pytest.raises(HTTPException) as denied:
                require_serving_intent(session, deployment, capability="model.infer")
            assert denied.value.status_code == 404
            with pytest.raises(inference.ModelInferenceError) as refused:
                inference.admit_inference(
                    session,
                    deployment_id=f.case.deployment,
                    actor_id=f.person.id,
                    idempotency_key=f"foreign-{uuid.uuid4()}",
                    rows=[{"left_text": "Acme", "right_text": "Acme Inc"}],
                )
            assert refused.value.status_code == 404
        _refused_by_receiver(f, kind="deployment", subject_id=f.case.deployment, branch=scope)


@pytest.fixture
def branch_m2(world, monkeypatch):
    with (
        serving_case(world, monkeypatch, managed=True, retain_training_source=True) as case,
        model_requester(world, case) as person,
        _branches(world, 1) as (branch,),
    ):
        with Session(world.owner_engine) as owner:
            model = owner.get(ModelAsset, case.model)
            model.release_policy = {
                "entity_encoder": {"enabled": True, "served_model_id": "reviewed-encoder"}
            }
            owner.add(model)
            owner.commit()
        config = {
            "blocking_rules": ["embedding_ann"],
            "embedding_provider": "lodge_model_asset",
            "embedding_project_id": str(world.f.project),
            "embedding_deployment_id": str(case.deployment),
            "embedding_model_asset_id": str(case.model),
            "embedding_model_version_id": str(case.version),
            "embedding_model_version": f"model-asset-{case.version}-{'a' * 12}",
            "embedding_model": "reviewed-encoder",
            "embedding_artifact_sha256": "a" * 64,
        }
        yield SimpleNamespace(world=world, case=case, person=person, branch=branch, config=config)


def test_branch_contract_mints_and_uses_the_m2_encoder_delegation(branch_m2, monkeypatch):
    f = branch_m2
    contract = _branch_contract(
        f.world, f.person, f.branch, splink_blocking_config=f.config, metadata_json={}
    )
    receipt = read_contract_model_delegation(contract)
    assert receipt is not None
    assert receipt["actor_id"] == str(f.person.id)
    assert receipt["project_branch_id"] == str(f.branch)
    with (
        system_actor(monkeypatch, f.world),
        Session(f.world.owner_engine) as owner,
        selected_branch_scope(f.branch),
    ):
        require_contract_encoder(
            owner,
            f.config,
            actor_id=None,
            project_id=f.world.f.project,
            requester_authority=receipt,
            contract_id=contract.id,
            contract_version=contract.version,
        )
