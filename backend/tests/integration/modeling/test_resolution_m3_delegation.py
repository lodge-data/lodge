"""Configured M3 scores in workers only as the person who authorized its exact pins."""

import copy
import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

from backend.api.admin_entity.resolution_contracts.serialization import _contract_to_read
from backend.config import settings
from backend.core.agent.ontology_workspace.resolution_contract_actions import (
    _agent_metadata_json,
)
from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.projects.projects import Project
from backend.modules.modeling import inference
from backend.modules.ontology.cross_project_resolution import adjudication as cross_project
from backend.modules.ontology.identity_resolution.candidates import governed_scoring
from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    CONTRACT_SCORER_DELEGATION_KEY,
)
from backend.modules.ontology.identity_resolution.contract_policy_identity import (
    adjudication_policy_fingerprint,
)
from backend.modules.ontology.identity_resolution.model_delegation import seal_receipt
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT
from backend.modules.ontology.identity_resolution.scorer_delegation import (
    SCORER_DELEGATION_INTENT,
    SCORER_DELEGATION_PURPOSE,
    SCORER_DELEGATION_SCHEMA,
    read_contract_scorer_delegation,
    scorer_pin,
    validate_scorer_delegation,
)
from backend.modules.ontology.identity_resolution.scoring_models import (
    ReadyResolutionModel,
    resolution_model_metadata,
)
from backend.modules.ontology.identity_resolution.types import (
    AdjudicatorFailedError,
    InvalidResolutionContractError,
)
from backend.modules.project_branches.merge_resolution_contracts import (
    main_contract,
    promote_branch_resolution_contract,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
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


@pytest.fixture
def scorer_access(world, monkeypatch):
    monkeypatch.setattr(settings, "deployment_plan", "enterprise")
    with (
        serving_case(
            world,
            monkeypatch,
            managed=True,
            retain_training_source=True,
            role="resolution_scorer",
        ) as case,
        model_requester(world, case) as person,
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
        with native_person(person.id, caller=person.caller), Session(world.owner_engine) as owner:
            contract = supersede_contract(
                owner,
                tenant_id=world.f.tenant,
                project_id=world.f.project,
                entity_type_name=f"m3-delegation-{uuid.uuid4().hex[:8]}",
                current=None,
                strategy="probabilistic_auto",
                # A caller-supplied receipt is discarded, never trusted.
                metadata_json={**metadata, CONTRACT_SCORER_DELEGATION_KEY: {"actor_id": "x"}},
                created_by=person.id,
                updated_by=person.id,
            )
            owner.commit()
            owner.refresh(contract)
            authority = read_contract_scorer_delegation(contract)
            owner.expunge(contract)
        assert authority is not None and authority["actor_id"] == str(person.id)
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
                }, "m3-delegation-provider"

        monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)
        try:
            yield SimpleNamespace(
                world=world,
                case=case,
                person=person,
                metadata=metadata,
                contract=contract,
                authority=authority,
                calls=calls,
            )
        finally:
            with Session(world.owner_engine) as owner:
                owner.execute(
                    text("DELETE FROM model_inference_requests WHERE model_id=:model"),
                    {"model": case.model},
                )
                owner.commit()


def _requests(f):
    with Session(f.world.owner_engine) as owner:
        return owner.exec(
            select(ModelInferenceRequest).where(ModelInferenceRequest.model_id == f.case.model)
        ).all()


def _set_metadata(f, metadata):
    with Session(f.world.owner_engine) as owner:
        owner.execute(
            text(
                "UPDATE entity_resolution_contracts SET metadata_json=CAST(:m AS jsonb) "
                "WHERE id=:id"
            ),
            {"id": f.contract.id, "m": json.dumps(metadata)},
        )
        owner.commit()


def _worker_scorer(f, monkeypatch):
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        contract = owner.get(EntityResolutionContract, f.contract.id)
        return governed_scoring.configured_model_batch_scorer(
            owner, contract=contract, model_identity="m3-delegation"
        )


def test_worker_run_requests_inference_as_the_delegator(scorer_access, monkeypatch):
    f = scorer_access
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        contract = owner.get(EntityResolutionContract, f.contract.id)
        score = governed_scoring.configured_model_batch_scorer(
            owner, contract=contract, model_identity="m3-delegation"
        )
        assert score([["Acme", "Acme Inc", "same domain"]]) == [
            {"outcome": DISTINCT, "confidence": 0.99}
        ]
    requests = _requests(f)
    assert [(row.requested_by, row.status) for row in requests] == [(f.person.id, "succeeded")]
    assert len(f.calls) == 1


def test_cross_project_adjudication_scores_through_the_delegation(scorer_access, monkeypatch):
    f = scorer_access
    monkeypatch.setattr(
        governed_scoring,
        "configured_model_scoring_metadata",
        lambda *args, **kwargs: {
            "model_id": "m3-test",
            "render_version": 7,
            "outcome_auto_thresholds": {DISTINCT: 0.9, "same_entity": 0.9},
        },
    )
    entities = {
        entity_id: Entity(
            id=entity_id,
            project_id=f.world.f.project,
            canonical_name=name,
            entity_type="organization",
            properties={},
            aliases=[],
            mention_count=1,
        )
        for entity_id, name in ((uuid.uuid4(), "Acme Holdings"), (uuid.uuid4(), "Acme Foods"))
    }
    left, right = entities
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        contract = owner.get(EntityResolutionContract, f.contract.id)
        outcomes, backends = cross_project.adjudicate_pairs(
            owner,
            contract=contract,
            entities=entities,
            pairs={(left, right): 0.8},
            progress=None,
            checkpoint_store=None,
        )
    assert [resolution.outcome for resolution in outcomes.values()] == [DISTINCT]
    assert list(backends.values()) == ["learned_cross_encoder"]
    assert [row.requested_by for row in _requests(f)] == [f.person.id]


@pytest.mark.parametrize("damage", ["missing", "tampered", "other_version", "unsigned"])
def test_worker_without_a_valid_delegation_holds_before_any_inference(
    scorer_access, monkeypatch, damage
):
    f = scorer_access
    metadata = copy.deepcopy(f.contract.metadata_json)
    receipt = metadata[CONTRACT_SCORER_DELEGATION_KEY]
    if damage == "missing":
        metadata.pop(CONTRACT_SCORER_DELEGATION_KEY)
    elif damage == "tampered":
        receipt["actor_id"] = str(f.case.user.user_id)
    elif damage == "other_version":
        receipt["contract_version"] = f.contract.version + 1
    else:
        receipt.pop("signature")
    _set_metadata(f, metadata)
    with pytest.raises(AdjudicatorFailedError, match="not authorized.*save the contract again"):
        _worker_scorer(f, monkeypatch)
    assert _requests(f) == [] and f.calls == []


def test_receipt_is_bound_to_every_m3_pin(scorer_access):
    f = scorer_access

    def validate(metadata):
        return validate_scorer_delegation(
            f.authority,
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            project_branch_id=None,
            metadata=metadata,
            contract_id=f.contract.id,
            contract_version=f.contract.version,
        )

    assert validate(f.metadata) == f.authority
    for key, value in (
        ("learned_scorer_model_asset_id", str(uuid.uuid4())),
        ("learned_scorer_model_version_id", str(uuid.uuid4())),
        ("learned_scorer_deployment_id", str(uuid.uuid4())),
        ("learned_scorer_model_card_id", str(uuid.uuid4())),
        ("learned_scorer_served_model_id", "another-m3"),
        ("learned_scorer_render_version", 6),
        ("resolution_scoring_method", "deployment_default"),
    ):
        assert validate({**f.metadata, key: value}) is None, key


def test_deactivated_delegator_holds_at_the_next_batch(scorer_access, monkeypatch):
    f = scorer_access
    score = _worker_scorer(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        owner.execute(text("UPDATE users SET is_active=false WHERE id=:id"), {"id": f.person.id})
        owner.commit()
    with system_actor(monkeypatch, f.world):
        with pytest.raises(AdjudicatorFailedError, match="no longer active"):
            score([["Acme", "Acme Inc"]])
    assert _requests(f) == [] and f.calls == []


def test_another_person_cannot_borrow_the_stored_authority(scorer_access, monkeypatch):
    f = scorer_access
    with (
        native_person(uuid.UUID(f.case.user.user_id)),
        Session(f.world.owner_engine) as owner,
        pytest.raises(AdjudicatorFailedError, match="person who authorized"),
    ):
        contract = owner.get(EntityResolutionContract, f.contract.id)
        governed_scoring.configured_model_batch_scorer(
            owner, contract=contract, model_identity="m3-delegation"
        )
    assert _requests(f) == []


@pytest.mark.parametrize("pins_changed", [False, True])
def test_system_resave_preserves_unchanged_pins_and_drops_changed_ones(
    scorer_access, monkeypatch, pins_changed
):
    f = scorer_access
    metadata = {**f.metadata, "learned_scorer_render_version": 6 if pins_changed else 7}
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        current = owner.get(EntityResolutionContract, f.contract.id)
        successor = supersede_contract(
            owner,
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            entity_type_name=current.entity_type_name,
            current=current,
            preserve_model_delegation=True,
            metadata_json=metadata,
        )
        receipt = read_contract_scorer_delegation(successor)
        if pins_changed:
            assert receipt is None
            assert CONTRACT_SCORER_DELEGATION_KEY not in successor.metadata_json
        else:
            assert receipt is not None
            assert receipt["actor_id"] == str(f.person.id)
            assert receipt["contract_id"] == str(successor.id)
            assert receipt["previous_contract_id"] == str(current.id)
            # Re-signing authority is not a policy change.
            assert adjudication_policy_fingerprint(successor) == adjudication_policy_fingerprint(
                current
            )
        owner.rollback()


def _branch_version(f, *, branch_id, actor_id, metadata=None, receipt_branch_id=None):
    """A branch's own successor of ``f.contract``, authorized inside that branch.

    Transient: promotion reads only the row's identity and metadata, so the
    test needs no project branch row behind it.
    """
    metadata = dict(metadata or f.metadata)
    contract = EntityResolutionContract(
        id=uuid.uuid4(),
        tenant_id=f.world.f.tenant,
        project_id=f.world.f.project,
        project_branch_id=branch_id,
        entity_type_name=f.contract.entity_type_name,
        version=f.contract.version + 1,
        strategy=f.contract.strategy,
    )
    contract.metadata_json = {
        **metadata,
        CONTRACT_SCORER_DELEGATION_KEY: seal_receipt(
            schema=SCORER_DELEGATION_SCHEMA,
            intent=SCORER_DELEGATION_INTENT,
            purpose=SCORER_DELEGATION_PURPOSE,
            actor_id=actor_id,
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            project_branch_id=receipt_branch_id or branch_id,
            pin=scorer_pin(metadata),
            contract_id=contract.id,
            contract_version=contract.version,
        ),
    }
    return contract


def _promote(f, monkeypatch, promoted, *, metadata=None):
    """Branch merge's supersede: the system mints Main's successor of the branch version."""
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        current = owner.get(EntityResolutionContract, f.contract.id)
        successor = supersede_contract(
            owner,
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            entity_type_name=current.entity_type_name,
            current=current,
            preserve_model_delegation=True,
            authority_sources=(promoted, current),
            metadata_json=dict(metadata or promoted.metadata_json),
        )
        receipt = read_contract_scorer_delegation(successor)
        owner.rollback()
    return receipt


def test_merge_carries_the_branch_authority_onto_main(scorer_access, monkeypatch):
    f = scorer_access
    with Session(f.world.owner_engine) as owner:
        branch = new_branch(owner, owner.get(Project, f.world.f.project)).id
    try:
        # The person authorizes the model inside the branch: a branch-scoped receipt.
        with (
            native_person(f.person.id, caller=f.person.caller),
            Session(f.world.owner_engine) as owner,
            selected_branch_scope(branch),
        ):
            branch_version = supersede_contract(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                entity_type_name=f.contract.entity_type_name,
                current=None,
                strategy="probabilistic_auto",
                # Promotion only accepts blocking that can find name variants.
                splink_blocking_config={
                    "blocking_rules": [
                        "canonical_name_normalized",
                        "weak_identifier",
                        "name_trigram",
                    ]
                },
                metadata_json=f.metadata,
                created_by=f.person.id,
                updated_by=f.person.id,
            )
            owner.commit()
            owner.refresh(branch_version)
            owner.expunge(branch_version)
        assert read_contract_scorer_delegation(branch_version)["project_branch_id"] == str(branch)

        # Branch merge promotes it as the system, which cannot mint authority.
        with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
            promote_branch_resolution_contract(owner, contract=branch_version, actor_id=f.person.id)
            owner.flush()
            successor = main_contract(owner, branch_version)
            receipt = read_contract_scorer_delegation(successor)
            owner.rollback()
    finally:
        with f.world.owner_engine.begin() as cleanup:
            cleanup.execute(
                text("DELETE FROM entity_resolution_contracts WHERE project_branch_id = :b"),
                {"b": branch},
            )
            cleanup.execute(
                text("DELETE FROM project_branch_changes WHERE branch_id = :b"), {"b": branch}
            )
            cleanup.execute(text("DELETE FROM project_branches WHERE id = :b"), {"b": branch})
    # The branch's own authority, now scoped to Main, not Main's older receipt.
    assert receipt is not None
    assert receipt["actor_id"] == str(f.person.id)
    assert receipt["project_branch_id"] is None
    assert receipt["previous_contract_id"] == str(branch_version.id)


def test_merge_falls_back_to_mains_own_authority(scorer_access, monkeypatch):
    f = scorer_access
    # Signed for another branch: not this branch version's authority.
    promoted = _branch_version(
        f,
        branch_id=uuid.uuid4(),
        actor_id=uuid.UUID(f.case.user.user_id),
        receipt_branch_id=uuid.uuid4(),
    )
    assert read_contract_scorer_delegation(promoted) is None
    receipt = _promote(f, monkeypatch, promoted)
    assert receipt is not None and receipt["actor_id"] == str(f.person.id)
    assert receipt["previous_contract_id"] == str(f.contract.id)


def test_merge_never_carries_authority_over_changed_pins(scorer_access, monkeypatch):
    f = scorer_access
    changed = {**f.metadata, "learned_scorer_render_version": 6}
    promoted = _branch_version(
        f, branch_id=uuid.uuid4(), actor_id=uuid.UUID(f.case.user.user_id), metadata=changed
    )
    # The branch signed its own (changed) pins, so its authority still covers them;
    # Main's receipt, signed for render version 7, does not.
    assert _promote(f, monkeypatch, promoted)["actor_id"] == f.case.user.user_id
    # A successor whose pins differ from the branch's own is covered by nobody.
    other = {**changed, "learned_scorer_render_version": 5}
    assert _promote(f, monkeypatch, promoted, metadata=other) is None


def test_unreviewed_writers_cannot_save_a_configured_model(scorer_access):
    f = scorer_access
    for api_key in (False, True):
        with (
            api_key_origin_scope([str(uuid.uuid4())] if api_key else []),
            Session(f.world.owner_engine) as owner,
        ):
            current = owner.get(EntityResolutionContract, f.contract.id)
            with pytest.raises(HTTPException) as denied:
                supersede_contract(
                    owner,
                    tenant_id=f.world.f.tenant,
                    project_id=f.world.f.project,
                    entity_type_name=current.entity_type_name,
                    current=current,
                    preserve_model_delegation=True,
                )
            assert denied.value.status_code == 403
            owner.rollback()


def test_agents_cannot_write_and_readers_cannot_see_the_receipt(scorer_access):
    f = scorer_access
    with pytest.raises(InvalidResolutionContractError, match="model_scorer_delegation"):
        _agent_metadata_json({CONTRACT_SCORER_DELEGATION_KEY: f.authority})
    with Session(f.world.owner_engine) as owner:
        row = owner.get(EntityResolutionContract, f.contract.id)
        assert CONTRACT_SCORER_DELEGATION_KEY in row.metadata_json
        assert CONTRACT_SCORER_DELEGATION_KEY not in _contract_to_read(row).metadata_json
