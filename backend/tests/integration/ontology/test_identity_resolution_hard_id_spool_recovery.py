"""Recovery integration for durable external hard-ID decision batches."""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.hard_ids.candidate_spool as candidate_spool
import backend.modules.ontology.identity_resolution.runs.streamed_hard_id as streamed_hard_id
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionRunLease
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    RESOLUTION_RUN_FAILED,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.hard_ids.candidate_spool import (
    write_hard_identifier_spool_decisions,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    claim_resolution_run,
    reserve_resolution_run_recovery,
)
from backend.modules.ontology.identity_resolution.runs.streamed_hard_id import (
    classify_streamed_hard_identifier_spool,
    prepare_streamed_hard_identifier_preflight,
)

pytestmark = pytest.mark.integration


def test_external_spool_refuses_reconciliation_without_source_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = EntityResolutionRun(
        tenant_id=None,
        project_id=uuid.uuid4(),
        contract_id=uuid.uuid4(),
        contract_version=1,
        entity_type_name="publication",
        status="running",
    )
    contract = EntityResolutionContract(
        tenant_id=None,
        project_id=run.project_id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
    )
    monkeypatch.setattr(
        streamed_hard_id,
        "unapplied_accepted_merge_run_ids_and_count",
        lambda *_args, **_kwargs: ([], 1, False),
    )
    downstream = Mock(side_effect=AssertionError("unsafe lane continued"))
    monkeypatch.setattr(streamed_hard_id, "candidate_pair_actions", downstream)

    assert (
        prepare_streamed_hard_identifier_preflight(
            Mock(),
            run=run,
            contract=contract,
            active_revision_id=None,
            reuse_open_reviews=False,
        )
        is None
    )
    downstream.assert_not_called()


@pytest.mark.parametrize(
    (
        "apply_auto_merge",
        "block_activation",
        "expected_written",
        "expected_reconciliation",
        "expected_accepted",
        "expected_proposed",
    ),
    [
        (True, False, 2, 4, 6, 0),
        (False, False, 2, 0, 4, 2),
        (True, True, 0, 0, 4, 0),
    ],
)
def test_external_spool_recovers_after_committed_decision_batches(
    owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    apply_auto_merge: bool,
    block_activation: bool,
    expected_written: int,
    expected_reconciliation: int,
    expected_accepted: int,
    expected_proposed: int,
) -> None:
    owner_id = uuid.uuid4()
    project_id = uuid.uuid4()

    def cleanup() -> None:
        with Session(owner_engine) as cleanup_session:
            standalone_project = cleanup_session.get(Project, project_id)
            if standalone_project is not None:
                cleanup_session.delete(standalone_project)
            owner = cleanup_session.get(User, owner_id)
            if owner is not None:
                cleanup_session.delete(owner)
            cleanup_session.commit()

    request.addfinalizer(cleanup)
    with Session(owner_engine) as setup:
        owner = User(
            id=owner_id,
            email=f"hard-id-recovery-{owner_id}@test.local",
            display_name="Hard identifier recovery owner",
        )
        project = Project(
            id=project_id,
            tenant_id=None,
            name="Hard identifier recovery",
            owner_id=owner_id,
        )
        setup.add_all([owner, project])
        setup.commit()
        namespace = next(
            namespace
            for namespace in ir.seed_identity_namespaces(setup, tenant_id=project.tenant_id)
            if namespace.name == "doi"
        )
        contract = EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project_id,
            entity_type_name="publication",
            version=1,
            enabled=True,
            strategy="deterministic_only",
            hard_identifier_namespaces=["doi"],
            weak_identifier_namespaces=[],
            activation_gate_config={
                "enabled": True,
                **({"max_auto_merge_candidates": 0} if block_activation else {}),
            },
        )
        setup.add(contract)
        setup.flush()
        for pair_index in range(6):
            pair_entities = [
                Entity(
                    tenant_id=project.tenant_id,
                    project_id=project_id,
                    entity_type="publication",
                    canonical_name=f"Recovery publication {pair_index}-{mention_count}",
                    aliases=[],
                    properties={},
                    mention_count=mention_count,
                )
                for mention_count in (2, 1)
            ]
            setup.add_all(pair_entities)
            setup.flush()
            setup.add_all(
                [
                    EntityIdentifierClaim(
                        tenant_id=project.tenant_id,
                        project_id=project_id,
                        entity_id=entity.id,
                        entity_type_name="publication",
                        namespace_id=namespace.id,
                        namespace_name="doi",
                        raw_value=f"10.7300/recovery-{pair_index}",
                        normalized_value=f"10.7300/recovery-{pair_index}",
                        validation_status=IDENTIFIER_CLAIM_VALID,
                    )
                    for entity in pair_entities
                ]
            )
        root_run = EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project_id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            status="queued",
            engine="sql_deterministic",
        )
        setup.add(root_run)
        setup.flush()
        old_run = EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project_id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            status="running",
            engine="sql_deterministic",
            metadata_json={"resolution_cycle": {"cycle_run_id": str(root_run.id)}},
        )
        setup.add(old_run)
        setup.commit()
        root_run_id = root_run.id
        contract_id = contract.id
        old_run_id = old_run.id

    monkeypatch.setattr(candidate_spool, "_WRITE_BATCH_SIZE", 2)
    progress = Mock()
    progress.checkpoint.side_effect = [None, None, RuntimeError("injected worker crash")]
    with Session(owner_engine) as old_owner:
        loaded_run = old_owner.get(EntityResolutionRun, old_run_id)
        loaded_contract = old_owner.get(EntityResolutionContract, contract_id)
        assert loaded_run is not None
        assert loaded_contract is not None
        prepared = prepare_streamed_hard_identifier_preflight(
            old_owner,
            run=loaded_run,
            contract=loaded_contract,
            active_revision_id=None,
            reuse_open_reviews=False,
        )
        assert prepared is not None
        run_stats, action_counts = prepared
        classify_streamed_hard_identifier_spool(
            old_owner,
            run=loaded_run,
            preflight_stats=run_stats,
            preflight_action_counts=action_counts,
        )
        with pytest.raises(RuntimeError, match="injected worker crash"):
            write_hard_identifier_spool_decisions(
                old_owner,
                durable_session_factory=lambda: Session(owner_engine),
                run=loaded_run,
                contract=loaded_contract,
                actor_id=None,
                apply_auto_merge=True,
                stage_timings={},
                progress=progress,
            )
        old_owner.rollback()
    assert progress.checkpoint.call_count == 3

    with Session(owner_engine) as recovery_setup:
        durable_count = int(
            recovery_setup.execute(
                text(
                    """
                    SELECT count(*)
                    FROM entity_resolution_decisions
                    WHERE resolution_run_id = :run_id AND status = 'accepted'
                    """
                ),
                {"run_id": old_run_id},
            ).scalar_one()
        )
        assert durable_count == 4
        root_run = recovery_setup.get(EntityResolutionRun, root_run_id)
        assert root_run is not None
        execution_token = uuid.uuid4()
        assert (
            claim_resolution_run(
                recovery_setup,
                run_id=root_run.id,
                lease_token=execution_token,
            )
            is not None
        )
        root_run.status = "running"
        lease = recovery_setup.get(EntityResolutionRunLease, root_run.id)
        assert lease is not None
        lease.expires_at = utcnow() - timedelta(seconds=1)
        recovery_setup.add_all([root_run, lease])
        recovery_setup.commit()
        reservation_token = uuid.uuid4()
        assert reserve_resolution_run_recovery(
            recovery_setup,
            run_id=root_run.id,
            reservation_token=reservation_token,
        )
        replacement = EntityResolutionRun(
            tenant_id=None,
            project_id=project_id,
            contract_id=contract_id,
            contract_version=1,
            entity_type_name="publication",
            status="running",
            engine="sql_deterministic",
            metadata_json={"resolution_cycle": {"cycle_run_id": str(root_run.id)}},
        )
        recovery_setup.add(replacement)
        recovery_setup.commit()
        replacement_id = replacement.id

    import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs

    monkeypatch.setattr(
        resolution_runs,
        "build_candidate_results",
        lambda *_args, **_kwargs: pytest.fail("recovery used the legacy in-memory lane"),
    )
    with Session(owner_engine) as replacement_owner:
        replacement = replacement_owner.get(EntityResolutionRun, replacement_id)
        assert replacement is not None
        result = ir.run_contract_resolution(
            replacement_owner,
            tenant_id=None,
            project_id=project_id,
            run=replacement,
            durable_session_factory=lambda: Session(owner_engine),
            apply_auto_merge=apply_auto_merge,
        )
        result_counts = dict(result.run.counts)
        revision_metadata = (
            dict(result.graph_revision.metadata_json or {})
            if result.graph_revision is not None
            else None
        )
        candidate_summary = dict(result.run.metadata_json.get("candidate_summary") or {})
        replacement_owner.commit()

    assert result_counts["decisions_written"] == expected_written
    assert result_counts["accepted_merge_reconciliations"] == expected_reconciliation
    assert result_counts["graph_changing_decisions"] == (6 if expected_reconciliation else 0)
    assert candidate_summary["accepted_decision_reconciliation"]["count"] == (
        expected_reconciliation
    )
    if expected_reconciliation:
        assert revision_metadata is not None
        assert revision_metadata["membership_apply_strategy"] == "decision_disjoint_pairs"
    else:
        assert revision_metadata is None
    with Session(owner_engine) as verification:
        assert (
            int(
                verification.execute(
                    text(
                        """
                    SELECT count(DISTINCT pair_key)
                    FROM entity_resolution_decisions
                    WHERE project_id = :project_id AND status = 'accepted'
                    """
                    ),
                    {"project_id": project_id},
                ).scalar_one()
            )
            == expected_accepted
        )
        proposed = int(
            verification.execute(
                text(
                    """
                    SELECT count(*)
                    FROM entity_resolution_decisions
                    WHERE project_id = :project_id AND status = 'proposed'
                    """
                ),
                {"project_id": project_id},
            ).scalar_one()
        )
        assert proposed == expected_proposed
        stale_run = verification.get(EntityResolutionRun, old_run_id)
        assert stale_run is not None
        assert stale_run.status == RESOLUTION_RUN_FAILED
        assert stale_run.progress["detail"]["execution_state"] == "interrupted"
        assert (
            int(
                verification.execute(
                    text(
                        """
                    SELECT count(*)
                    FROM pg_catalog.pg_class
                    WHERE relname = 'tmp_single_hard_identifier_candidates'
                    """
                    )
                ).scalar_one()
            )
            == 0
        )
