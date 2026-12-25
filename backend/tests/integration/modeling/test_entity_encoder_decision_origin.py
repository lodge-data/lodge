"""Retained M2 origin survives the actual history promoter and nullable review links."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution.decision_result_access import (
    require_decision_model_reads,
)
from backend.modules.ontology.identity_resolution.model_result_origin import (
    MODEL_RESULT_ORIGIN,
    public_result_metadata,
)
from backend.modules.project_branches.merge_resolution_history import promote_resolution_history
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
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import _protected_input, _provider

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _decision(f, monkeypatch):
    _protected_input(f, property_only=False)
    with Session(f.world.owner_engine) as owner:
        owner.add(
            Entity(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type=f.contract.entity_type_name,
                canonical_name="Other complete origin input",
            )
        )
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    _provider(f, monkeypatch)
    run_id, _ = ordinary_m2_run(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        row = owner.exec(
            select(EntityResolutionDecision).where(
                EntityResolutionDecision.resolution_run_id == run_id
            )
        ).one()
        assert MODEL_RESULT_ORIGIN in row.prediction_metadata
        return run_id, row.id, dict(row.prediction_metadata)


def _read(f, identifier):
    with (
        tenant_scope(f.world.f.tenant),
        native_person(f.requester, caller=f.caller),
        Session(f.world.engine) as reader,
    ):
        row = reader.get(EntityResolutionDecision, identifier)
        require_decision_model_reads(reader, [row], user=f.caller)


def test_original_main_read_then_actual_run_delete_setnull_refuses_result(
    encoder_access, monkeypatch
):
    f = encoder_access
    run_id, decision_id, metadata = _decision(f, monkeypatch)
    _read(f, decision_id)
    assert MODEL_RESULT_ORIGIN not in public_result_metadata(metadata)
    with Session(f.world.owner_engine) as owner:
        owner.execute(text("DELETE FROM entity_resolution_runs WHERE id=:id"), {"id": run_id})
        owner.commit()
        row = owner.get(EntityResolutionDecision, decision_id)
        assert row.resolution_run_id is None
        assert row.prediction_metadata == metadata
    with pytest.raises(HTTPException) as denied:
        _read(f, decision_id)
    assert denied.value.status_code == 409


@pytest.mark.parametrize("phase", ["decision_runs_cleared", "runs"])
def test_normal_history_promoter_cannot_declassify_original_m2_output(
    encoder_access, monkeypatch, phase
):
    """Historical placement tests the mutator, without qualifying branch inference."""
    f = encoder_access
    run_id, decision_id, metadata = _decision(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        branch = ProjectBranch(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            name=f"origin-history-{uuid.uuid4().hex}",
        )
        owner.add(branch)
        owner.commit()
        with project_branch_scope(branch.id):
            branch_contract = EntityResolutionContract(
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                project_branch_id=branch.id,
                entity_type_name=f.contract.entity_type_name,
                version=f.contract.version + 1,
                splink_blocking_config={"embedding_model_version": "gemini-embedding-001"},
            )
            owner.add(branch_contract)
            owner.commit()
            branch_contract_id = branch_contract.id
            branch_contract_version = branch_contract.version
        # Retained original metadata is never resealed or changed by promotion.
        owner.execute(
            text(
                "UPDATE entity_resolution_decisions SET project_branch_id=:branch, "
                "status='rejected' WHERE id=:id"
            ),
            {"branch": branch.id, "id": decision_id},
        )
        owner.execute(
            text(
                "UPDATE entity_resolution_runs SET project_branch_id=:branch, "
                "contract_id=:contract, contract_version=:version, status=:status WHERE id=:id"
            ),
            {
                "branch": branch.id,
                "contract": branch_contract_id,
                "version": branch_contract_version,
                "status": "running" if phase == "decision_runs_cleared" else "completed",
                "id": run_id,
            },
        )
        if phase == "runs":
            successor = EntityResolutionContract(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type_name=f.contract.entity_type_name,
                version=branch_contract_version + 1,
                splink_blocking_config={"embedding_model_version": "gemini-embedding-001"},
            )
            owner.add(successor)
            owner.flush()
            successor_id = successor.id
        owner.commit()
        counts = promote_resolution_history(owner, branch, lambda *_: None, flip=False)
        assert counts[phase] == 1, counts
        owner.commit()
        owner.expire_all()
        row = owner.get(EntityResolutionDecision, decision_id)
        assert row.project_branch_id is None
        assert row.prediction_metadata == metadata
        if phase == "decision_runs_cleared":
            assert row.resolution_run_id is None
        else:
            run = owner.get(EntityResolutionRun, run_id)
            assert run.contract_id == successor_id and run.project_branch_id is None
    with pytest.raises(HTTPException) as denied:
        _read(f, decision_id)
    assert denied.value.status_code == 409


@pytest.mark.parametrize("origin", ["human", "gemini"])
def test_human_and_gemini_decisions_keep_existing_read_behavior(encoder_access, origin):
    f = encoder_access
    with Session(f.world.owner_engine) as owner:
        run_id = None
        if origin == "gemini":
            contract = EntityResolutionContract(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type_name="non_m2_review",
                version=1,
                splink_blocking_config={"embedding_model_version": "gemini-embedding-001"},
            )
            owner.add(contract)
            owner.flush()
            run = EntityResolutionRun(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                contract_id=contract.id,
                contract_version=contract.version,
                entity_type_name=contract.entity_type_name,
                status="completed",
            )
            owner.add(run)
            owner.flush()
            run_id = run.id
        row = EntityResolutionDecision(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            entity_type_name="non_m2_review",
            pair_key=f"import:{uuid.uuid4()}",
            source_kind="manual" if origin == "human" else "embedding",
            evidence_label="Review",
            evidence_value="Complete existing review",
            resolution_run_id=run_id,
            prediction_metadata={"reviewed": True},
        )
        owner.add(row)
        owner.commit()
        identifier = row.id
    _read(f, identifier)
