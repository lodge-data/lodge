"""System resolution jobs cannot borrow the model creator's current source authority."""

import copy
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.db.access_settings import current_access_settings
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.access.users import User
from backend.models.knowledge.entity_embedding_reconcile import EntityEmbeddingReconcileRun
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.classification import (
    CandidateBatchState,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _embedding_candidate_result,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation import (
    run_resolution_embedding_preflight,
)
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    entity_embedder_from_blocking_config,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
    model_asset_reader,
)
from backend.modules.ontology.identity_resolution.candidates.partition_checkpoints import (
    process_candidate_partition,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import CHECKPOINT_MODEL_INPUT
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.tests.integration.access.test_model_snapshot_access import access_fixture as access_fixture
from backend.tests.integration.access.test_model_snapshot_access import iceberg_catalog as iceberg_catalog
from backend.tests.integration.access.test_model_snapshot_access import native_storage as native_storage
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person, system_actor

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


class Checkpoints:
    def __init__(self):
        self.run_id = uuid.uuid4()
        self.payloads = {}
        self.loads = []

    def load(self, *, kind, input_digest):
        self.loads.append(kind)
        return copy.deepcopy(self.payloads.get((kind, input_digest)))

    def save(self, *, kind, input_digest, payload, **_):
        self.payloads[kind, input_digest] = copy.deepcopy(payload)


def _run(f):
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=f.world.f.tenant,
        project_id=f.world.f.project,
        created_by=f.requester,
        contract_id=f.contract.id,
        contract_version=f.contract.version,
        metadata_json={MODEL_REQUESTER_KEY: f.authority},
    )


def _contract(f):
    return f.contract


def _partition(session, f, store, contract, run, builder):
    return process_candidate_partition(
        session,
        checkpoint_store=store,
        run=run,
        contract=contract,
        state=CandidateBatchState(),
        pair_actions={},
        seen_digests=set(),
        progress=None,
        lane="embedding_ann",
        shard_index=0,
        shard_count=1,
        settings=f.config,
        source_policy=SimpleNamespace(
            blocking_namespaces=[],
            hard_namespaces=[],
            weak_namespaces=[],
            concrete_roles={},
            concrete_source_asset_conflicts={},
            concrete_strategies={},
            blocking_property_rules=[],
            concrete_property_rules={},
        ),
        scope=SimpleNamespace(all_world=True, comparable=[], excluded_non_world=[]),
        embedding_safety_cap_multiplier=1,
        embedding_frontier_entity_ids=None,
        scoring_batch_size=100,
        build_pair_result=builder,
        score_batch=Mock(side_effect=AssertionError("empty fixture must not score")),
    )


@pytest.mark.parametrize("cache", ["completed", "input"])
def test_skipped_refresh_cannot_restore_cache_after_requester_source_revocation(
    encoder_access, monkeypatch, cache
):
    f = encoder_access
    store, run, contract = Checkpoints(), _run(f), _contract(f)
    builder = Mock(
        return_value=BlockedCandidatePairsResult(
            pair_keys=[],
            entity_ids=set(),
            stats={"embedding_input_count": 0},
            model_inputs=[],
            model_input_floor=[],
            model_input_export_floor=[],
            model_input_schema_markings=[],
        )
    )
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        assert _partition(owner, f, store, contract, run, builder).fresh_pair_count == 0
        if cache == "input":
            store.payloads = {
                key: value
                for key, value in store.payloads.items()
                if key[0] in {"candidate_input_v1", CHECKPOINT_MODEL_INPUT}
            }
        builder.reset_mock()
        assert _partition(owner, f, store, contract, run, builder).fresh_pair_count == 0
        builder.assert_not_called()
        f.grant()
        monkeypatch.setenv("LODGE_SKIP_EMBEDDING_PREFLIGHT", "1")
        run_resolution_embedding_preflight(
            owner,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            contract=contract,
            actor_id=run.created_by,
        )
        store.loads.clear()
        with pytest.raises(HTTPException) as denied:
            _partition(owner, f, store, contract, run, builder)
        assert denied.value.status_code == 403
        assert store.loads == []
        builder.assert_not_called()


def test_fresh_ann_uses_saved_requester_and_refuses_before_namespace_read(
    encoder_access, monkeypatch
):
    f = encoder_access
    ann = Mock(return_value=BlockedCandidatePairsResult(pair_keys=[], entity_ids=set(), stats={}))
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates.embedding_blocking."
        "embedding_blocked_candidate_pairs",
        ann,
    )
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        _embedding_candidate_result(owner, run=_run(f), contract=_contract(f), settings=f.config)
        ann.assert_called_once()
        f.grant()
        ann.reset_mock()
        with pytest.raises(HTTPException) as denied:
            _embedding_candidate_result(
                owner, run=_run(f), contract=_contract(f), settings=f.config
            )
        assert denied.value.status_code == 403
        ann.assert_not_called()


@pytest.mark.parametrize(
    "actor",
    [
        "missing",
        "disabled",
        "password_reset",
        "foreign",
        "service_account",
        "legacy",
        "unsigned",
        "wrong_marker",
    ],
)
def test_invalid_requester_never_borrows_model_creator(encoder_access, monkeypatch, actor):
    f = encoder_access
    requester = f.requester
    authority = copy.deepcopy(f.authority)
    if actor == "legacy":
        authority = None
    elif actor == "unsigned":
        authority.pop("signature")
    elif actor in {"missing", "wrong_marker"}:
        authority["actor_id"] = None if actor == "missing" else str(uuid.uuid4())
    if actor in {"disabled", "password_reset", "foreign"}:
        with Session(f.world.owner_engine) as owner:
            person = owner.get(User, requester)
            if actor == "disabled":
                person.is_active = False
            elif actor == "password_reset":
                person.force_password_change = True
            else:
                person.tenant_id = None
            owner.add(person)
            owner.commit()
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        scope = principal_scope(AccessPrincipal("service_account", str(requester)))
        if actor != "service_account":
            scope = principal_scope(None)
        with scope, pytest.raises((HTTPException, PermissionError)):
            with model_asset_reader(
                owner,
                f.config,
                actor_id=None if actor == "missing" else requester,
                project_id=f.world.f.project,
                contract_id=f.contract.id,
                contract_version=f.contract.version,
                requester_authority=authority,
            ):
                pytest.fail("invalid requester entered model reader")


@pytest.mark.parametrize("throws", [False, True])
def test_invocation_reopens_reader_and_restores_system_identity(
    encoder_access, monkeypatch, throws
):
    f = encoder_access
    from backend.modules.modeling import inference

    calls = []

    def admitted(reader, **kwargs):
        assert_governed(reader)
        identity = reader.execute(
            text("SELECT current_user, current_setting('lodge.principal_id')")
        ).one()
        assert identity[1] == str(f.requester)
        assert str(f.requester) != f.case.user.user_id
        calls.append(identity[0])
        if throws:
            raise ValueError("admission exception")
        return SimpleNamespace(
            replay=SimpleNamespace(predictions=[{"embedding": [0.0] * 1024}]),
            request_id=uuid.uuid4(),
        )

    monkeypatch.setattr(inference, "admit_inference", admitted)
    no_execution = Mock(side_effect=AssertionError("must not spend inference"))
    monkeypatch.setattr(inference, "execute_inference", no_execution)
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        outer = (
            current_access_settings(),
            current_project_branch_id(),
            owner.scalar(text("SELECT current_user")),
        )
        embed, _ = entity_embedder_from_blocking_config(
            f.config,
            session=owner,
            actor_id=f.requester,
            project_id=f.world.f.project,
            requester_authority=f.authority,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )
        if throws:
            with pytest.raises(ValueError, match="admission exception"):
                embed(["complete entity text"], source_refs=[f.input_ref])
        else:
            assert embed(["complete entity text"], source_refs=[f.input_ref]).vectors == [
                [0.0] * 1024
            ]
        assert len(calls) == 1
        assert outer == (
            current_access_settings(),
            current_project_branch_id(),
            owner.scalar(text("SELECT current_user")),
        )
        f.grant()
        with pytest.raises(HTTPException) as denied:
            embed(["changed entity text"], source_refs=[f.input_ref])
        assert denied.value.status_code == 403
        assert len(calls) == 1
        no_execution.assert_not_called()


def test_key_origin_cannot_be_admitted_or_replayed_as_native_requester(encoder_access, monkeypatch):
    f = encoder_access
    from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
        create_queued_embedding_reconcile,
        embedding_reconcile_payload,
        request_embedding_reconcile_cancel,
    )
    from backend.modules.ontology.identity_resolution.runs import run_requests

    with Session(f.world.owner_engine) as owner:
        contract = EntityResolutionContract(
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            entity_type_name="credential-admission-probe",
            splink_blocking_config=f.config,
        )
        owner.add(contract)
        owner.commit()
        monkeypatch.setattr(
            run_requests, "validated_resolution_contract", lambda *_a, **_k: (contract, "test")
        )
        with native_person(f.requester):
            native = run_requests.create_queued_resolution_run(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                contract_id=uuid.uuid4(),
                actor_id=f.requester,
            )
            assert native.metadata_json[MODEL_REQUESTER_KEY]["actor_id"] == str(f.requester)
            owner.rollback()
            with api_key_origin_scope([uuid.uuid4()]), pytest.raises(HTTPException) as denied:
                run_requests.create_queued_resolution_run(
                    owner,
                    tenant_id=f.world.f.tenant,
                    project_id=f.world.f.project,
                    contract_id=uuid.uuid4(),
                    actor_id=f.requester,
                )
            assert denied.value.status_code == 403
            with api_key_origin_scope([uuid.uuid4()]), pytest.raises(HTTPException) as denied:
                create_queued_embedding_reconcile(
                    owner,
                    tenant_id=f.world.f.tenant,
                    project_id=f.world.f.project,
                    actor_id=f.requester,
                )
            assert denied.value.status_code == 403
            reconcile = create_queued_embedding_reconcile(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                actor_id=f.requester,
            )
            request_embedding_reconcile_cancel(owner, run=reconcile)
            assert all(
                value["actor_id"] == str(f.requester)
                for value in reconcile.progress[MODEL_REQUESTER_KEY].values()
            )
            assert MODEL_REQUESTER_KEY not in embedding_reconcile_payload(reconcile)["progress"]
        with (
            system_actor(monkeypatch, f.world),
            api_key_origin_scope([uuid.uuid4()]),
            principal_scope(AccessPrincipal("user", str(f.requester))),
        ):
            with pytest.raises(HTTPException) as denied:
                with model_asset_reader(
                    owner,
                    f.config,
                    actor_id=f.requester,
                    requester_authority=f.authority,
                    contract_id=f.contract.id,
                    contract_version=f.contract.version,
                ):
                    pytest.fail("key origin became a native reader")
            assert denied.value.status_code == 403


def test_restored_background_user_cannot_mint_or_borrow_native_authority(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.modules.ontology.identity_resolution.model_delegation import admit_model_delegation

    with system_actor(monkeypatch, f.world, "advance_managed_pipeline_run"):
        with principal_scope(AccessPrincipal("user", str(f.requester))):
            with Session(f.world.owner_engine) as owner, pytest.raises(HTTPException) as denied:
                admit_model_delegation(
                    owner,
                    actor_id=f.requester,
                    project_id=f.world.f.project,
                    tenant_id=f.world.f.tenant,
                    project_branch_id=None,
                    blocking_config=f.config,
                    contract_id=f.contract.id,
                    contract_version=f.contract.version,
                )
            assert denied.value.status_code == 403
            with Session(f.world.owner_engine) as owner, pytest.raises(HTTPException) as denied:
                with model_asset_reader(owner, f.config):
                    pytest.fail("lost background credential became native authority")
            assert denied.value.status_code == 403


def test_cycle_child_retains_exact_parent_receipt_and_legacy_stays_refused(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.models.knowledge.identity_resolution import EntityResolutionRun
    from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
        resolution_requester_authority,
    )

    with Session(f.world.owner_engine) as owner:
        contract = f.contract
        root = EntityResolutionRun(
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name=contract.entity_type_name,
            created_by=f.requester,
            status="failed",
            metadata_json={MODEL_REQUESTER_KEY: f.authority},
        )
        owner.add(root)
        owner.commit()
        with system_actor(monkeypatch, f.world):
            args = dict(
                actor_id=f.requester,
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                cycle_run_id=root.id,
                blocking_config=f.config,
                contract_id=f.contract.id,
                contract_version=f.contract.version,
            )
            assert resolution_requester_authority(owner, **args) == f.authority
            root.metadata_json = {}
            owner.add(root)
            owner.flush()
            with pytest.raises(HTTPException) as denied:
                resolution_requester_authority(owner, **args)
            assert denied.value.status_code == 403


def test_reconcile_worker_uses_persisted_requester_instead_of_queued_identity(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.modules.ontology.identity_resolution.candidates import embedding_reconciliation
    from backend.workers.entity_embedding_reconcile import run_entity_embedding_reconcile_actor

    with Session(f.world.owner_engine) as owner:
        contract = EntityResolutionContract(
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            entity_type_name="encoder-authority-probe",
            splink_blocking_config=f.config,
        )
        owner.add(contract)
        owner.commit()
        from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
            create_queued_embedding_reconcile,
        )

        with native_person(f.requester):
            run = create_queued_embedding_reconcile(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                actor_id=f.requester,
            )
        owner.commit()
        run_id = run.id

    def refresh(session, embed, **_):
        # The actual worker/claim/reconcile/factory chain must deliver created_by.
        f.grant()
        with pytest.raises(HTTPException) as denied:
            embed(["A source no longer available to the job requester"], source_refs=[f.input_ref])
        assert denied.value.status_code == 403
        raise denied.value

    refresh_calls = Mock(wraps=refresh)
    monkeypatch.setattr(embedding_reconciliation, "refresh_entity_embeddings", refresh_calls)
    with system_actor(monkeypatch, f.world, "run_entity_embedding_reconcile_actor"):
        with pytest.raises(HTTPException) as denied:
            run_entity_embedding_reconcile_actor.fn(str(run_id))
        assert denied.value.status_code == 403
    refresh_calls.assert_called_once()
    with Session(f.world.owner_engine) as owner:
        assert owner.get(EntityEmbeddingReconcileRun, run_id).status == "failed"
        assert owner.get(EntityEmbeddingReconcileRun, run_id).progress[MODEL_REQUESTER_KEY][
            str(f.contract.id)
        ]["actor_id"] == str(f.requester)
