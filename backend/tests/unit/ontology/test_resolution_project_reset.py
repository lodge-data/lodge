from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlmodel import col, select

import backend.modules.ontology.identity_resolution.runs.reset as reset_module
from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionCheckpoint,
)
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    RESOLUTION_RUN_COMPLETED,
    EntityGraphRevision,
    EntityIdentifierClaim,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
    IdentityNamespace,
)
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    PROJECTOR_ID as M3_SPECIALIZATION_PROJECTOR_ID,
)
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    RELATIONSHIP_PLAN_SCHEMA,
    import_specialization_relationship_plan_rows,
)
from backend.modules.ontology.resolution.helpers import entity_snapshot
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE

pytestmark = pytest.mark.integration


def test_project_reset_is_rejected_inside_a_branch(db_session, project) -> None:
    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(BranchScopeViolation, match="Main-only external mutation"):
            reset_module.reset_project_resolution_state(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                actor_id=None,
                preserve_run_id=uuid.uuid4(),
            )


def test_project_reset_removes_all_resolution_outputs_but_preserves_sources(
    db_session,
    project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Source entity",
    )
    source_child = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Source entity division",
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        strategy="probabilistic_auto",
        enabled=True,
    )
    baseline = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="baseline",
    )
    derived_revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=2,
        status="inactive",
        source_kind="resolution_run",
    )
    db_session.add_all([source, source_child, contract, baseline, derived_revision])
    db_session.flush()
    prior_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="organization",
        status=RESOLUTION_RUN_COMPLETED,
    )
    reset_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="organization",
    )
    db_session.add_all([prior_run, reset_run])
    db_session.flush()
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=f"{source.id}:{uuid.uuid4()}",
        source_entity_id=source.id,
        source_entity_snapshot={},
        candidate_entity_snapshot={},
        source_kind="learned_reject",
        evidence_label="m3",
        evidence_value="distinct",
        resolution_run_id=prior_run.id,
    )
    db_session.add(decision)
    db_session.flush()
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=prior_run.id,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name="organization",
            pair_key=decision.pair_key,
            source_entity_id=source.id,
            source_kind="learned_reject",
            score=0.9,
            action="cannot_link",
            explanation="test",
            decision_id=decision.id,
        )
    )
    checkpoint_key = (
        f"internal/entity-resolution/checkpoints/{project.id}/m3_batch_v1/{'a' * 64}.json.gz"
    )
    db_session.add(
        EntityResolutionCheckpoint(
            tenant_id=project.tenant_id,
            project_id=project.id,
            producer_run_id=prior_run.id,
            checkpoint_kind="m3_batch",
            input_digest="a" * 64,
            artifact_key=checkpoint_key,
            artifact_sha256="b" * 64,
            row_count=1,
            completed_at=datetime.now(UTC),
        )
    )
    imported = import_specialization_relationship_plan_rows(
        db_session,
        rows=[
            {
                "schema": RELATIONSHIP_PLAN_SCHEMA,
                "relationship_type": SPECIALIZATION_RELATIONSHIP_TYPE,
                "from_entity_id": str(source_child.id),
                "to_entity_id": str(source.id),
                "confidence": 0.9,
                "package_id": f"resolution_run:{prior_run.id}",
                "rationale": "test specialization",
                "properties": {},
            }
        ],
        project_id=project.id,
        tenant_id=project.tenant_id,
        apply=True,
        accept=True,
        batch_id=f"resolution_run_{prior_run.id}",
    )
    assert imported.stats["accepted"] == 1
    proposal = db_session.exec(
        select(OntologyGraphFactProposal).where(
            col(OntologyGraphFactProposal.projector_id) == M3_SPECIALIZATION_PROJECTOR_ID
        )
    ).one()
    baseline_id = baseline.id
    derived_revision_id = derived_revision.id
    db_session.commit()

    activated: list[uuid.UUID] = []
    monkeypatch.setattr(
        reset_module,
        "activate_entity_graph_revision",
        lambda _session, *, revision_id, **_kwargs: activated.append(revision_id),
    )
    monkeypatch.setattr(
        reset_module,
        "_compact_reset_tables",
        lambda _session, **_kwargs: None,
    )
    deleted_checkpoint_keys: list[str] = []
    fake_storage = type(
        "FakeStorage",
        (),
        {
            "list": lambda _self, *, prefix="": iter([checkpoint_key]),
            "delete": lambda _self, key: deleted_checkpoint_keys.append(key),
        },
    )()
    monkeypatch.setattr(reset_module, "get_object_storage", lambda: fake_storage)

    checkpoints = 0

    def checkpoint() -> None:
        nonlocal checkpoints
        checkpoints += 1

    counts = reset_module.reset_project_resolution_state(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=None,
        preserve_run_id=reset_run.id,
        checkpoint=checkpoint,
    )
    db_session.commit()

    assert activated == [baseline_id]
    assert db_session.get(Entity, source.id) is not None
    assert db_session.get(Entity, source_child.id) is not None
    assert db_session.get(EntityResolutionRun, prior_run.id) is not None
    assert db_session.get(EntityResolutionRun, reset_run.id) is not None
    assert db_session.get(EntityGraphRevision, baseline_id) is not None
    assert db_session.get(EntityGraphRevision, derived_revision_id) is None
    assert (
        list(
            db_session.exec(
                select(EntityResolutionDecision).where(
                    col(EntityResolutionDecision.project_id) == project.id
                )
            )
        )
        == []
    )
    assert (
        list(
            db_session.exec(
                select(EntityResolutionCandidate).where(
                    col(EntityResolutionCandidate.project_id) == project.id
                )
            )
        )
        == []
    )
    assert (
        list(
            db_session.exec(
                select(EntityResolutionCheckpoint).where(
                    col(EntityResolutionCheckpoint.project_id) == project.id
                )
            )
        )
        == []
    )
    assert db_session.get(OntologyGraphFactProposal, proposal.id) is None
    assert deleted_checkpoint_keys == [checkpoint_key]
    assert checkpoints >= 8
    assert counts == {
        "baseline_revision_id": str(baseline_id),
        "prior_runs_preserved": 1,
        "derived_graph_revisions_deleted": 1,
        "resolution_candidates_deleted": 1,
        "resolution_decisions_deleted": 1,
        "human_decisions_kept": 0,
        "human_decisions_discarded": 0,
        "scorer_checkpoints_deleted": 1,
        "scorer_checkpoint_artifacts_deleted": 1,
        "specialization_proposals_deleted": 1,
        "specialization_relationships_retracted": 1,
        "physical_merges_restored": 0,
        "identifier_claims_restored": 0,
    }


def test_project_reset_restores_legacy_physical_merge_snapshots(
    db_session,
    project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Keeper before",
        aliases=["Keeper before"],
        properties={
            "city": "Madison",
            "_tabular": {
                "datatable_id": str(uuid.uuid4()),
                "mapping_id": str(uuid.uuid4()),
                "row_key": "keeper-row",
            },
        },
    )
    retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Retired before",
        aliases=["Retired before"],
        properties={
            "city": "Milwaukee",
            "_tabular": {
                "datatable_id": str(uuid.uuid4()),
                "mapping_id": str(uuid.uuid4()),
                "row_key": "retired-row",
            },
        },
    )
    baseline = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="baseline",
    )
    db_session.add_all([keeper, retired, baseline])
    db_session.flush()
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name=f"license_{uuid.uuid4().hex}",
        display_name="License",
    )
    db_session.add(namespace)
    db_session.flush()
    retired_tabular = retired.properties["_tabular"]
    claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=retired.id,
        entity_type_name=retired.entity_type,
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="ABC-1",
        normalized_value="abc-1",
        source_asset_kind="datatable",
        source_asset_id=uuid.UUID(retired_tabular["datatable_id"]),
        source_locator={"row_key": retired_tabular["row_key"]},
        metadata_json={"mapping_id": retired_tabular["mapping_id"]},
    )
    db_session.add(claim)
    db_session.flush()
    keeper_before = entity_snapshot(keeper)
    retired_before = entity_snapshot(retired)
    history = EntityMergeHistory(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="food_facility",
        keeper_entity_id=keeper.id,
        retired_entity_id=retired.id,
        keeper_entity_snapshot_before=keeper_before,
        retired_entity_snapshot_before=retired_before,
        keeper_entity_snapshot_after={**keeper_before, "canonical_name": "Merged"},
        merged_at=datetime.now(UTC),
    )
    db_session.add(history)
    keeper.canonical_name = "Merged"
    keeper.aliases = ["Keeper before", "Retired before"]
    db_session.add(keeper)
    retired_id = retired.id
    db_session.delete(retired)
    db_session.commit()

    monkeypatch.setattr(
        reset_module,
        "activate_entity_graph_revision",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        reset_module,
        "_compact_reset_tables",
        lambda _session, **_kwargs: None,
    )
    counts = reset_module.reset_project_resolution_state(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=None,
        preserve_run_id=uuid.uuid4(),
    )

    restored_keeper = db_session.get(Entity, keeper.id)
    restored_retired = db_session.get(Entity, retired_id)
    assert restored_keeper is not None
    assert restored_keeper.canonical_name == "Keeper before"
    assert restored_keeper.aliases == ["Keeper before"]
    assert restored_retired is not None
    assert restored_retired.canonical_name == "Retired before"
    assert restored_retired.properties["city"] == "Milwaukee"
    assert restored_retired.source_asset_kind == "datatable"
    assert restored_retired.source_identity_key == "retired-row"
    db_session.refresh(claim)
    assert claim.entity_id == restored_retired.id
    assert db_session.get(EntityMergeHistory, history.id) is None
    assert counts["physical_merges_restored"] == 1
    assert counts["identifier_claims_restored"] == 1


def test_project_reset_preserves_approved_name_rules(
    db_session,
    project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reset unwinds resolution OUTPUT. Name rules are input policy.

    Restarting from source deliberately throws away every merge, decision and
    scorer checkpoint so the next cycle classifies each pair again. Approved
    name rules are not part of that: a human or agent read the corpus and
    decided that a canonical name denotes one entity, and nothing about
    re-running resolution makes that judgement stale. Clearing them stays
    explicit -- retract through the name-rule lane, or pass ``name_rules=[]``
    when authoring a contract version.
    """

    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        strategy="probabilistic_auto",
        enabled=True,
        name_rules=[
            {
                "normalized_name": "cia",
                "display_name": "CIA",
                "decision": "same_entity",
                "note": "one agency in this corpus",
                "approved_by": None,
                "approved_via": "human",
                "aliases": ["central intelligence agency"],
            }
        ],
    )
    baseline = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="baseline",
    )
    db_session.add_all([contract, baseline])
    db_session.flush()
    reset_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="organization",
    )
    db_session.add(reset_run)
    db_session.commit()

    monkeypatch.setattr(
        reset_module,
        "activate_entity_graph_revision",
        lambda _session, *, revision_id, **_kwargs: None,
    )
    monkeypatch.setattr(reset_module, "_compact_reset_tables", lambda _session, **_kwargs: None)
    monkeypatch.setattr(
        reset_module,
        "get_object_storage",
        lambda: type(
            "FakeStorage",
            (),
            {"list": lambda _self, *, prefix="": iter(()), "delete": lambda _self, key: None},
        )(),
    )

    reset_module.reset_project_resolution_state(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=None,
        preserve_run_id=reset_run.id,
    )
    db_session.commit()

    surviving = db_session.exec(
        select(EntityResolutionContract).where(
            col(EntityResolutionContract.project_id) == project.id
        )
    ).all()
    assert [rule["normalized_name"] for contract in surviving for rule in contract.name_rules] == [
        "cia"
    ]
