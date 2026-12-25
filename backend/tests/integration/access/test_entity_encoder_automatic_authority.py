"""Native contract delegation survives real materialization and ordinary worker execution."""

import copy
import uuid
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.auth.api_key_origin import api_key_origin_scope, current_api_key_origin
from backend.core.middleware.principal_context import get_access_principal
from backend.models.knowledge.entity_embedding_reconcile import EntityEmbeddingReconcileRun
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _embedding_candidate_result,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
)
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.integration.tabular.test_tabular_materialization_requests_resolution import (
    _resolution_stage,
)
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person, system_actor
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _FencedCheckpoint,
    _mapping_fixture,
    _materialize,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("world", ["native"], indirect=True),
    pytest.mark.usefixtures("native_scratch_for_small_tests"),
]


def _mapping_contract(owner, f):
    from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
    from backend.modules.ontology.identity_resolution.model_delegation import (
        read_contract_model_delegation,
    )

    project = owner.get(Project, f.world.f.project)
    table, mapping = _mapping_fixture(owner, project, suffix=f"-m2-{uuid.uuid4().hex[:8]}")
    with native_person(f.requester):
        contract = supersede_contract(
            owner,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=mapping.mapping_config["entity_type"],
            current=None,
            strategy="probabilistic_auto",
            splink_blocking_config=f.config,
            metadata_json={
                "binary_fs_scorer": {
                    "enabled": True,
                    "acknowledged_binary_entity_type": True,
                    "comparisons": [{"field": "canonical_name"}],
                }
            },
            created_by=f.requester,
            updated_by=f.requester,
            qa_sample_size=0,
        )
        owner.commit()
    authority = read_contract_model_delegation(contract)
    assert authority is not None
    return table, mapping, contract, authority


def _materialize_with_delegation(owner, f, monkeypatch, *, invalid=None, machine_origin=()):
    from backend.modules.ontology.identity_resolution.model_delegation import (
        CONTRACT_MODEL_DELEGATION_KEY,
    )

    table, mapping, contract, admitted = _mapping_contract(owner, f)
    if invalid is not None:
        authority = copy.deepcopy(admitted)
        if invalid == "legacy":
            authority = None
        elif invalid == "foreign_project":
            authority["project_id"] = str(uuid.uuid4())
        elif invalid == "changed_pin":
            authority["pins"][0]["model_version_id"] = str(uuid.uuid4())
        elif invalid == "cross_row":
            authority = f.authority
        else:
            authority = {
                key: value
                for key, value in authority.items()
                if key
                in {
                    "schema",
                    "kind",
                    "actor_id",
                    "project_id",
                    "tenant_id",
                    "project_branch_id",
                    "intent",
                    "pins",
                }
            }
        contract.metadata_json = {
            **contract.metadata_json,
            CONTRACT_MODEL_DELEGATION_KEY: authority,
        }
        owner.add(contract)
        owner.commit()
    with (
        system_actor(monkeypatch, f.world, "run_tabular_materialization_actor"),
        api_key_origin_scope(machine_origin),
    ):
        run = _materialize(
            owner,
            table=table,
            mapping=mapping,
            rows=_ROWS,
            checkpoint=_FencedCheckpoint(owner),
        )
        owner.commit()
    assert run.status == "completed", run.failures
    return run, mapping


def test_real_materialization_uses_native_model_delegator_without_changing_source_actor(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.modules.ontology.identity_resolution.candidates import (
        embedding_blocking,
        model_asset_encoder,
    )

    actual_encoder = model_asset_encoder.ready_entity_encoder_for_deployment

    def encoder_as_delegate(reader, **kwargs):
        assert_governed(reader)
        assert get_access_principal().principal_id == str(f.requester)
        return actual_encoder(reader, **kwargs)

    checked = Mock(wraps=encoder_as_delegate)
    monkeypatch.setattr(model_asset_encoder, "ready_entity_encoder_for_deployment", checked)
    ann = Mock(wraps=embedding_blocking.embedding_blocked_candidate_pairs)
    monkeypatch.setattr(embedding_blocking, "embedding_blocked_candidate_pairs", ann)
    with Session(f.world.owner_engine) as owner:
        materialized, _ = _materialize_with_delegation(owner, f, monkeypatch)
        stage = _resolution_stage(owner, materialized)
        assert stage["details"]["outcome"] == "enqueued"
        run = owner.get(EntityResolutionRun, uuid.UUID(stage["details"]["resolution_run_id"]))
        assert run.created_by == uuid.UUID(f.case.user.user_id)
        assert run.created_by != f.requester
        from backend.modules.ontology.identity_resolution.model_delegation import (
            read_contract_model_delegation,
        )

        contract = owner.get(EntityResolutionContract, run.contract_id)
        assert run.metadata_json[MODEL_REQUESTER_KEY] == read_contract_model_delegation(contract)
        assert run.metadata_json[MODEL_REQUESTER_KEY]["actor_id"] == str(f.requester)
        assert run.metadata_json[MODEL_REQUESTER_KEY]["contract_id"] == str(contract.id)
        with system_actor(monkeypatch, f.world):
            result = _embedding_candidate_result(
                owner, run=run, contract=contract, settings=contract.splink_blocking_config
            )
            assert result is not None
            assert ann.call_count == 1
            assert checked.call_count >= 1
            f.grant()
            with pytest.raises(HTTPException) as denied:
                _embedding_candidate_result(
                    owner, run=run, contract=contract, settings=contract.splink_blocking_config
                )
            assert denied.value.status_code == 403
            assert ann.call_count == 1


@pytest.mark.parametrize("signed", [True, False])
def test_machine_ingestion_consumes_only_the_existing_signed_automatic_policy(
    encoder_access, monkeypatch, signed
):
    f = encoder_access
    origin = [str(uuid.uuid4())]
    with Session(f.world.owner_engine) as owner:
        materialized, _ = _materialize_with_delegation(
            owner,
            f,
            monkeypatch,
            invalid=None if signed else "legacy",
            machine_origin=origin,
        )
        stage = _resolution_stage(owner, materialized)
        if not signed:
            assert stage["details"]["outcome"] == "skipped"
            assert "Authorize" in stage["details"]["detail"]
            return
        run = owner.get(EntityResolutionRun, uuid.UUID(stage["details"]["resolution_run_id"]))
        contract = owner.get(EntityResolutionContract, run.contract_id)
        assert run.created_by == uuid.UUID(f.case.user.user_id)
        assert run.metadata_json[MODEL_REQUESTER_KEY]["actor_id"] == str(f.requester)
        with system_actor(monkeypatch, f.world), api_key_origin_scope(origin):
            assert (
                _embedding_candidate_result(
                    owner, run=run, contract=contract, settings=contract.splink_blocking_config
                )
                is not None
            )
            assert list(current_api_key_origin()) == origin


@pytest.mark.parametrize(
    "invalid", ["legacy", "foreign_project", "changed_pin", "cross_row", "forged_shape"]
)
def test_automatic_materialization_reports_reauthorization_without_minting_native_proof(
    encoder_access, monkeypatch, invalid
):
    f = encoder_access
    with Session(f.world.owner_engine) as owner:
        materialized, _ = _materialize_with_delegation(owner, f, monkeypatch, invalid=invalid)
        stage = _resolution_stage(owner, materialized)
        assert stage["details"]["outcome"] == "skipped"
        assert "Authorize" in stage["details"]["detail"]
        assert (
            owner.exec(
                select(EntityResolutionRun).where(
                    EntityResolutionRun.project_id == f.world.f.project
                )
            ).all()
            == []
        )


def test_real_reconcile_worker_refreshes_embeddings_as_saved_native_requester(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.modules.modeling import inference
    from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
        create_queued_embedding_reconcile,
    )
    from backend.workers.entity_embedding_reconcile import run_entity_embedding_reconcile_actor

    calls = []

    from backend.tests.support.entity_encoder_inputs import _provider

    received = _provider(f, monkeypatch)
    actual_admit = inference.admit_inference

    def admit_without_spend(reader, **kwargs):
        assert_governed(reader)
        assert get_access_principal().principal_id == str(f.requester)
        calls.append(len(kwargs["rows"]))
        return actual_admit(reader, **kwargs)

    monkeypatch.setattr(inference, "admit_inference", admit_without_spend)
    with Session(f.world.owner_engine) as owner:
        _, mapping = _materialize_with_delegation(owner, f, monkeypatch)
        entity_type = mapping.mapping_config["entity_type"]
        with native_person(f.requester):
            run = create_queued_embedding_reconcile(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                actor_id=f.requester,
            )
            owner.commit()
            run_id = run.id
    with system_actor(monkeypatch, f.world, "run_entity_embedding_reconcile_actor"):
        run_entity_embedding_reconcile_actor.fn(str(run_id))
    with Session(f.world.owner_engine) as owner:
        run = owner.get(EntityEmbeddingReconcileRun, run_id)
        assert run.status == "succeeded", run.error
        assert run.results[entity_type]["embedded"] == len(_ROWS)
        assert all(
            receipt["actor_id"] == str(f.requester)
            for receipt in run.progress[MODEL_REQUESTER_KEY].values()
        )
    assert sum(calls) == len(_ROWS)
    assert received.call_count == 1


@pytest.mark.parametrize("damaged", ["missing", "copied_receipt"])
def test_reconcile_does_not_borrow_one_contracts_receipt_for_the_same_encoder(
    encoder_access, monkeypatch, damaged
):
    f = encoder_access
    from backend.modules.modeling import inference
    from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
        create_queued_embedding_reconcile,
    )
    from backend.workers.entity_embedding_reconcile import run_entity_embedding_reconcile_actor

    provider = Mock(side_effect=AssertionError("invalid contract must not invoke inference"))
    monkeypatch.setattr(inference, "execute_inference", provider)
    with Session(f.world.owner_engine) as owner:
        _, mapping = _materialize_with_delegation(owner, f, monkeypatch)
        with native_person(f.requester, caller=f.caller):
            job = create_queued_embedding_reconcile(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                actor_id=f.requester,
            )
            owner.commit()
        receipts = copy.deepcopy(job.progress[MODEL_REQUESTER_KEY])
        mapping_contract = owner.exec(
            select(EntityResolutionContract).where(
                EntityResolutionContract.entity_type_name == mapping.mapping_config["entity_type"],
                EntityResolutionContract.enabled.is_(True),
            )
        ).one()
        assert len(receipts) == 2
        if damaged == "missing":
            receipts.pop(str(mapping_contract.id))
        else:
            receipts[str(mapping_contract.id)] = receipts[str(f.contract.id)]
        job.progress = {**job.progress, MODEL_REQUESTER_KEY: receipts}
        owner.add(job)
        owner.commit()
        job_id = job.id
    with system_actor(monkeypatch, f.world, "run_entity_embedding_reconcile_actor"):
        with pytest.raises(HTTPException) as denied:
            run_entity_embedding_reconcile_actor.fn(str(job_id))
        assert denied.value.status_code == 403
    with Session(f.world.owner_engine) as owner:
        assert owner.get(EntityEmbeddingReconcileRun, job_id).status == "failed"
    provider.assert_not_called()


@pytest.mark.parametrize("admitted", [True, False])
def test_pending_promotion_rebinds_the_signed_successor_and_refuses_unadmitted_retry(
    encoder_access, monkeypatch, app, admitted
):
    f = encoder_access
    from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
    from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
        promote_pending_resolution_run,
    )

    with Session(f.world.owner_engine) as owner:
        materialized, _ = _materialize_with_delegation(owner, f, monkeypatch)
        detail = _resolution_stage(owner, materialized)["details"]
        pending = owner.get(EntityResolutionRun, uuid.UUID(detail["resolution_run_id"]))
        original_actor = pending.created_by
        original_trigger = copy.deepcopy(pending.metadata_json["requested"]["trigger"])
        old_receipt = copy.deepcopy(pending.metadata_json[MODEL_REQUESTER_KEY])
        previous = owner.get(EntityResolutionContract, pending.contract_id)

        def successor():
            return supersede_contract(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                entity_type_name=pending.entity_type_name,
                current=previous,
                created_by=uuid.UUID(f.case.user.user_id),
                updated_by=uuid.UUID(f.case.user.user_id),
            )

        if admitted:
            with native_person(uuid.UUID(f.case.user.user_id), caller=f.case.user):
                current = successor()
        else:
            with system_actor(monkeypatch, f.world):
                current = successor()
        owner.commit()
        with system_actor(monkeypatch, f.world):
            promoted = promote_pending_resolution_run(
                owner, project_id=f.world.f.project, entity_type_name=pending.entity_type_name
            )
        owner.refresh(pending)
        assert pending.contract_id == current.id and pending.contract_version == current.version
        assert pending.created_by == original_actor
        assert pending.metadata_json["requested"]["trigger"] == original_trigger
        if admitted:
            assert promoted == pending.id and pending.status == "queued"
            receipt = pending.metadata_json[MODEL_REQUESTER_KEY]
            assert receipt["contract_id"] == str(current.id)
            assert receipt["contract_version"] == current.version
            assert receipt["actor_id"] == f.case.user.user_id
            assert receipt["signature"] != old_receipt["signature"]
            with system_actor(monkeypatch, f.world):
                assert (
                    _embedding_candidate_result(
                        owner,
                        run=pending,
                        contract=current,
                        settings=current.splink_blocking_config,
                    )
                    is not None
                )
        else:
            assert promoted is None and pending.status == "failed"
            assert pending.metadata_json[MODEL_REQUESTER_KEY] == old_receipt
            assert "Authorize" in pending.error_text
            run_id = pending.id

    if not admitted:
        from fastapi.testclient import TestClient

        from backend.api.auth import dependencies
        from backend.core.auth.local import LocalAuthProvider
        from backend.core.db import session as sessions
        from backend.core.middleware.authz_memo import AuthzMemoMiddleware
        from backend.models.access.users import User
        from backend.tests.support.http_fixtures import _token_for

        def factory():
            return Session(f.world.engine)

        monkeypatch.setattr(sessions, "_session_factory", factory)
        monkeypatch.setattr(
            dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory)
        )
        app.add_middleware(AuthzMemoMiddleware)
        with Session(f.world.owner_engine) as owner:
            token = _token_for(owner.get(User, f.requester))
        with TestClient(
            app,
            headers={
                "Authorization": "Bearer " + token,
                "X-Tenant-Id": str(f.world.f.tenant),
            },
        ) as client:
            response = client.post(f"/api/admin/entity-resolution-runs/{run_id}/retry")
            assert response.status_code == 409, response.text
            assert "Authorize" in response.json()["detail"]
        with Session(f.world.owner_engine) as owner:
            assert owner.get(EntityResolutionRun, run_id).status == "failed"
