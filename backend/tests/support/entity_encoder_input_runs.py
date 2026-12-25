"""Ordinary authoring, queueing, checkpointing and candidate persistence for M2."""

import uuid

from sqlmodel import Session, select

from backend.models.knowledge.identity_resolution import EntityResolutionCandidate
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.identity_resolution.contract_admin import create_resolution_contract
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    ResolutionCheckpointStore,
)
from backend.modules.ontology.identity_resolution.model_delegation import (
    read_contract_model_delegation,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
from backend.tests.support.entity_encoder_access import native_person, system_actor


def ordinary_m2_run(f, monkeypatch, *, require_candidates=True):
    with Session(f.world.owner_engine) as owner:
        with native_person(f.requester, caller=f.caller):
            contract = create_resolution_contract(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                entity_type_name=f.contract.entity_type_name,
                strategy="probabilistic_auto",
                splink_blocking_config=f.config,
                qa_sample_size=0,
                candidate_storage_policy={"retain_decision_candidates": True},
                actor_id=f.requester,
                metadata_json={
                    # Each run states its own policy: a rejection settled under an equal
                    # policy is terminal, so a repeat run would have no pair to score.
                    "fixture_policy": uuid.uuid4().hex,
                    "binary_fs_scorer": {
                        "enabled": True,
                        "acknowledged_binary_entity_type": True,
                        "comparisons": [{"field": "canonical_name"}],
                    },
                },
            )
            run = create_queued_resolution_run(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                contract_id=contract.id,
                actor_id=f.requester,
            )
            owner.commit()
        checkpoint = ResolutionCheckpointStore(
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            run_id=run.id,
            session_factory=lambda: Session(f.world.owner_engine),
            storage=get_object_storage(),
        )
        with system_actor(monkeypatch, f.world):
            run_contract_resolution(
                owner,
                tenant_id=f.world.f.tenant,
                project_id=f.world.f.project,
                actor_id=f.requester,
                run=run,
                apply_auto_merge=False,
                compile_graph_revision=False,
                include_sql_blocking=False,
                checkpoint_store=checkpoint,
            )
            owner.commit()
        owner.refresh(run)
        assert run.status == "completed"
        candidates = owner.exec(
            select(EntityResolutionCandidate).where(EntityResolutionCandidate.run_id == run.id)
        ).all()
        if require_candidates:
            assert candidates
        f.contract = contract
        f.authority = read_contract_model_delegation(contract)
        return run.id, [candidate.id for candidate in candidates]
