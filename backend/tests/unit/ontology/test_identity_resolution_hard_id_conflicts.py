import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.hard_ids.hard_ids as identity_resolution_hard_ids  # noqa: E501
import backend.modules.ontology.identity_resolution.revisions.revision_decisions as identity_resolution_revision_decisions  # noqa: E501
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevisionMembership,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project


def test_single_hard_identifier_namespace_skips_secondary_claim_conflict_scan(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI publication A",
        aliases=[],
        properties={"doi": "10.7300/single-hard"},
        mention_count=3,
    )
    second = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI publication B",
        aliases=[],
        properties={"doi": "10.7300/single-hard"},
        mention_count=2,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all([first, second, contract])
    db_session.commit()

    def fail_multi_namespace_scan(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("single hard namespace should not require multi-namespace scan")

    monkeypatch.setattr(
        identity_resolution_hard_ids,
        "multi_hard_identifier_candidates_from_db",
        fail_multi_namespace_scan,
    )

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["cannot_link"] == 0
    assert result.graph_revision is not None


def test_single_hard_identifier_sql_path_preserves_keeper_ordering(
    db_session: Session,
    project: Project,
) -> None:
    more_sources = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI more sources",
        aliases=[],
        properties={"doi": "10.7300/sql-keeper"},
        mention_count=3,
        source_documents=["a", "b"],
    )
    fewer_sources = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI fewer sources",
        aliases=[],
        properties={"doi": "10.7300/sql-keeper"},
        mention_count=3,
        source_documents=["a"],
    )
    lower_mentions = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI lower mentions",
        aliases=[],
        properties={"doi": "10.7300/sql-keeper"},
        mention_count=1,
        source_documents=["a", "b", "c"],
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all([fewer_sources, more_sources, lower_mentions, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    hard_summary = result.run.metadata_json["candidate_summary"]["hard_identifier"]
    assert hard_summary["implementation"] == "postgres_external_pair_spool"
    assert result.run.counts["auto_merge"] == 2
    assert result.graph_revision is not None
    memberships = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            col(EntityGraphRevisionMembership.revision_id) == result.graph_revision.id
        )
    ).all()
    assert {row.canonical_entity_id for row in memberships} == {more_sources.id}
    assert {row.member_entity_id for row in memberships} == {
        fewer_sources.id,
        lower_mentions.id,
    }


def test_disjoint_hard_identifier_pair_uses_set_based_revision_compile(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI publication keeper",
        aliases=[],
        properties={"doi": "10.7300/set-based"},
        mention_count=3,
    )
    retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI publication retired",
        aliases=[],
        properties={"doi": "10.7300/set-based"},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all([keeper, retired, contract])
    db_session.commit()

    class FailingUnionFind:
        def __init__(self) -> None:
            raise AssertionError("disjoint pair should use set-based revision compile")

    monkeypatch.setattr(identity_resolution_revision_decisions, "_UnionFind", FailingUnionFind)

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    assert result.graph_revision is not None
    membership = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            col(EntityGraphRevisionMembership.revision_id) == result.graph_revision.id
        )
    ).one()
    assert membership.canonical_entity_id == keeper.id
    assert membership.member_entity_id == retired.id
    assert membership.source_decision_id is not None


def test_conflicting_secondary_hard_id_blocks_mixed_identifier_cluster(
    db_session: Session,
    project: Project,
) -> None:
    first = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI publication A",
        aliases=[],
        properties={"doi": "10.7300/conflict", "pmid": "111"},
        mention_count=3,
    )
    second = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI publication B",
        aliases=[],
        properties={"doi": "10.7300/conflict", "pmid": "222"},
        mention_count=2,
    )
    missing_secondary = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Shared DOI publication without PMID",
        aliases=[],
        properties={"doi": "10.7300/conflict"},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi", "pmid"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all([first, second, missing_secondary, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    assert result.run.counts["auto_merge"] == 0
    assert result.run.counts["cannot_link"] == 3
    assert result.run.counts["graph_changing_decisions"] == 0
    assert result.graph_revision is None
    assert {candidate.source_kind for candidate in result.candidates} == {
        "hard_identifier_conflict_block"
    }
    for candidate in result.candidates:
        assert candidate.action == "cannot_link"
        assert candidate.evidence["conflicts"][0]["namespace"] == "pmid"
        assert candidate.evidence["conflicts"][0]["distinct_value_count"] == 2


def test_hard_id_conflict_blocks_do_not_stop_safe_merge_activation(
    db_session: Session,
    project: Project,
) -> None:
    safe_left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Safe DOI publication A",
        aliases=[],
        properties={"doi": "10.7300/safe", "pmid": "333"},
        mention_count=3,
    )
    safe_right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Safe DOI publication B",
        aliases=[],
        properties={"doi": "10.7300/safe", "pmid": "333"},
        mention_count=2,
    )
    conflict_left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Conflicting DOI publication A",
        aliases=[],
        properties={"doi": "10.7300/conflict", "pmid": "111"},
        mention_count=3,
    )
    conflict_right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Conflicting DOI publication B",
        aliases=[],
        properties={"doi": "10.7300/conflict", "pmid": "222"},
        mention_count=2,
    )
    conflict_missing_secondary = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Conflicting DOI publication without PMID",
        aliases=[],
        properties={"doi": "10.7300/conflict"},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi", "pmid"],
        weak_identifier_namespaces=[],
        activation_gate_config={
            "enabled": True,
            "max_hard_identifier_conflicts": 0,
            "max_duplicate_block_size": 25,
        },
    )
    db_session.add_all(
        [
            safe_left,
            safe_right,
            conflict_left,
            conflict_right,
            conflict_missing_secondary,
            contract,
        ]
    )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    gate = result.run.metadata_json["activation_gate"]
    hard_summary = result.run.metadata_json["candidate_summary"]["hard_identifier"]
    assert gate["status"] == "pass"
    assert gate["metrics"]["hard_identifier_conflicts"] == 0
    assert gate["metrics"]["blocked_hard_identifier_conflicts"] == 3
    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["cannot_link"] == 3
    assert result.run.counts["candidates_generated"] == 4
    assert result.run.counts["candidates_stored"] == 0
    assert result.run.counts["candidates_compacted"] == 0
    assert result.run.counts["decisions_written"] == 4
    assert result.run.counts["graph_changing_decisions"] == 1
    storage = result.run.metadata_json["candidate_summary"]["candidate_storage"]
    assert storage["generated"] == 4
    assert storage["retained"] == 0
    assert storage["compacted"] == 0
    assert hard_summary["candidate_persistence"] == "transient_decision_inputs"
    assert result.graph_revision is not None
    statuses = {
        decision.status
        for decision in db_session.exec(
            select(EntityResolutionDecision).where(
                col(EntityResolutionDecision.project_id) == project.id
            )
        )
    }
    assert statuses == {"accepted", "rejected"}


def test_large_hard_id_conflict_blocks_use_bounded_cannot_link_persistence(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Oversized conflict publication {index}",
            aliases=[],
            properties={"doi": "10.7300/oversized-conflict", "pmid": str(10_000 + index)},
            mention_count=1,
        )
        for index in range(26)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi", "pmid"],
        weak_identifier_namespaces=[],
        activation_gate_config={
            "enabled": True,
            "fail_on_candidate_truncation": True,
            "max_duplicate_block_size": 25,
            "max_hard_identifier_conflicts": 0,
        },
    )
    db_session.add_all([*entities, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    gate = result.run.metadata_json["activation_gate"]
    hard_summary = result.run.metadata_json["candidate_summary"]["hard_identifier"]
    storage = result.run.metadata_json["candidate_summary"]["candidate_storage"]
    assert result.graph_revision is None
    assert result.run.counts["candidates_generated"] == 25
    assert result.run.counts["candidates_stored"] == 0
    assert result.run.counts["candidates_compacted"] == 0
    assert result.run.counts["decisions_written"] == 25
    assert result.run.counts["cannot_link"] == 25
    assert result.run.counts["candidate_pairs_considered"] == 25
    assert storage["generated"] == 25
    assert storage["retained"] == 0
    assert storage["compacted"] == 0
    assert hard_summary["candidate_persistence"] == "transient_decision_inputs"
    assert hard_summary["candidate_pairs_truncated"] is True
    assert hard_summary["conflict_blocks_truncated"] == 1
    assert gate["status"] == "pass"
    assert gate["metrics"]["candidate_truncated"] is True
    assert gate["metrics"]["largest_duplicate_block"] == 26
    assert gate["reasons"] == []
