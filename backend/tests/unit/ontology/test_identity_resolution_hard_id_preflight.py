import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.hard_ids.candidate_spool import (
    hard_identifier_spool_fast_path_blocker,
    hard_identifier_spool_stats,
    iter_hard_identifier_candidate_batches,
    mark_direct_relationship_collapses,
    populate_hard_identifier_spool,
)
from backend.modules.ontology.identity_resolution.hard_ids.candidate_spool_sql import (
    HAS_AFFECTED_MEMBERSHIP_SQL,
    HAS_DIRECT_PROTECTED_CANNOT_LINK_SQL,
    HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL,
    MARK_RELATIONSHIP_COLLAPSES_SQL,
)
from backend.modules.ontology.identity_resolution.hard_ids.single_hard_id import (
    single_hard_identifier_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.types import pair_key


class _ScalarResult:
    def __init__(self, value: bool) -> None:
        self.value = value

    def scalar_one(self) -> bool:
        return self.value


@pytest.mark.parametrize(
    ("active_revision_id", "sql_results", "expected"),
    [
        (None, [True], "candidate_endpoint_reused"),
        (uuid.uuid4(), [False, True], "affected_active_membership"),
        (None, [False, True], "protected_cannot_link"),
        (None, [False, False, True], "incompatible_relationship_endpoint_type"),
        (None, [False, False, False], None),
    ],
)
def test_hard_identifier_spool_fast_path_fails_closed_for_graph_constraints(
    active_revision_id: uuid.UUID | None,
    sql_results: list[bool],
    expected: str | None,
) -> None:
    session = Mock()
    session.execute.side_effect = [_ScalarResult(value) for value in sql_results]
    run = SimpleNamespace(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )
    contract = SimpleNamespace(entity_type_name="publication", cannot_link_rules=[])

    assert (
        hard_identifier_spool_fast_path_blocker(
            session,
            run=run,
            contract=contract,
            active_revision_id=active_revision_id,
        )
        == expected
    )


def test_hard_identifier_spool_refuses_property_cannot_link_rules_without_sql() -> None:
    session = Mock()

    blocker = hard_identifier_spool_fast_path_blocker(
        session,
        run=SimpleNamespace(tenant_id=None, project_id=uuid.uuid4()),
        contract=SimpleNamespace(
            entity_type_name="publication",
            cannot_link_rules=[{"property": "jurisdiction"}],
        ),
        active_revision_id=None,
    )

    assert blocker == "property_cannot_link_rules"
    session.execute.assert_not_called()


def test_endpoint_requirement_guard_uses_branch_relationship_overlay() -> None:
    assert "relationship.project_branch_id = :current_project_branch_id" in (
        HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL
    )


def test_endpoint_requirement_guard_uses_each_endpoint_index_without_or() -> None:
    sql = HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL

    assert "relationship.from_entity_id = affected.entity_id" in sql
    assert "relationship.to_entity_id = affected.entity_id" in sql
    assert "UNION ALL" in sql
    assert "relationship.from_entity_id IN" not in sql
    assert "relationship.to_entity_id IN" not in sql


def test_membership_guard_uses_each_endpoint_index_without_or() -> None:
    assert "affected.entity_id = membership.member_entity_id" in HAS_AFFECTED_MEMBERSHIP_SQL
    assert "affected.entity_id = membership.canonical_entity_id" in (
        HAS_AFFECTED_MEMBERSHIP_SQL
    )
    assert "UNION ALL" in HAS_AFFECTED_MEMBERSHIP_SQL
    assert "OR affected.entity_id" not in HAS_AFFECTED_MEMBERSHIP_SQL


def test_relationship_guard_uses_directed_index_joins_without_endpoint_or() -> None:
    sql = MARK_RELATIONSHIP_COLLAPSES_SQL
    assert "UNION ALL" in sql
    assert "relationship.from_entity_id = candidate.source_entity_id" in sql
    assert "relationship.from_entity_id = candidate.candidate_entity_id" in sql
    assert "OR\n        (" not in sql


def test_protected_decision_guard_checks_every_group_member_with_equality_joins() -> None:
    sql = HAS_DIRECT_PROTECTED_CANNOT_LINK_SQL
    assert "decision.source_entity_id = member.entity_id" in sql
    assert "other_member.entity_id = decision.candidate_entity_id" in sql
    assert "other_member.keeper_id = member.keeper_id" in sql
    assert "OR\n        (" not in sql


def test_single_hard_identifier_preflight_respects_protected_pair_actions(
    db_session: Session,
    project: Project,
) -> None:
    namespace = next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == "doi"
    )
    keeper_id = uuid.uuid4()
    duplicate_id = uuid.uuid4()
    keeper = Entity(
        id=keeper_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Protected DOI keeper",
        aliases=[],
        properties={},
        mention_count=2,
    )
    duplicate = Entity(
        id=duplicate_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Protected DOI duplicate",
        aliases=[],
        properties={},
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
    )
    db_session.add_all([keeper, duplicate, contract])
    db_session.flush()
    db_session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity_id,
                entity_type_name="publication",
                namespace_id=namespace.id,
                namespace_name="doi",
                raw_value="10.7300/protected-pair",
                normalized_value="10.7300/protected-pair",
                validation_status=IDENTIFIER_CLAIM_VALID,
            )
            for entity_id in (keeper_id, duplicate_id)
        ]
    )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="running",
        engine="sql_deterministic",
    )
    db_session.add(run)
    db_session.flush()

    result = single_hard_identifier_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        namespace="doi",
        pair_actions={pair_key(keeper_id, duplicate_id): RESOLUTION_CANDIDATE_CANNOT_LINK},
        persist_candidates=False,
    )

    assert result.candidates == []
    assert result.stats["implementation"] == "sql_ranked_pairs"
    assert result.stats["auto_merge"] == 0
    assert result.stats["candidate_pairs"] == 0


def test_hard_identifier_spool_preserves_direct_relationship_hold(
    db_session: Session,
    project: Project,
) -> None:
    namespace = next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == "doi"
    )
    entities: list[Entity] = []
    claims: list[EntityIdentifierClaim] = []
    for pair_index in range(2):
        for mention_count in (2, 1):
            entity = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="publication",
                canonical_name=f"Publication {pair_index}-{mention_count}",
                aliases=[],
                properties={},
                mention_count=mention_count,
            )
            entities.append(entity)
            db_session.add(entity)
            db_session.flush()
            claims.append(
                EntityIdentifierClaim(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    entity_id=entity.id,
                    entity_type_name="publication",
                    namespace_id=namespace.id,
                    namespace_name="doi",
                    raw_value=f"10.7300/spool-{pair_index}",
                    normalized_value=f"10.7300/spool-{pair_index}",
                    validation_status=IDENTIFIER_CLAIM_VALID,
                )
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
    )
    db_session.add_all([*claims, contract])
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="running",
        engine="sql_deterministic",
    )
    db_session.add_all(
        [
            run,
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=entities[0].id,
                to_entity_id=entities[1].id,
                relationship_type="cites",
            ),
        ]
    )
    db_session.flush()

    before = populate_hard_identifier_spool(
        db_session,
        run=run,
        contract=contract,
        namespace="doi",
        pair_actions={},
    )

    assert before.candidate_pairs == 2
    assert before.auto_merge == 2
    assert (
        hard_identifier_spool_fast_path_blocker(
            db_session,
            run=run,
            contract=contract,
            active_revision_id=None,
        )
        is None
    )
    assert mark_direct_relationship_collapses(db_session, run=run) == 1
    after = hard_identifier_spool_stats(db_session)
    assert after.auto_merge == 1
    assert after.review == 1
    candidates = [
        candidate
        for batch in iter_hard_identifier_candidate_batches(
            db_session,
            run=run,
            contract=contract,
        )
        for candidate in batch
    ]
    assert sorted(candidate.action for candidate in candidates) == ["auto_merge", "review"]
    held = next(candidate for candidate in candidates if candidate.action == "review")
    assert held.evidence["auto_merge_blocked_reasons"] == ["would_collapse_relationship"]


def test_single_hard_identifier_query_includes_main_and_selected_branch_claims(
    db_session: Session,
    project: Project,
) -> None:
    namespace = next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == "doi"
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="hard-id-branch",
    )
    db_session.add(branch)
    db_session.flush()
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=project_branch_id,
            entity_type="publication",
            canonical_name=label,
            aliases=[],
            properties={},
            mention_count=mention_count,
        )
        for project_branch_id, label, mention_count in (
            (None, "Main publication", 2),
            (branch.id, "Branch publication", 1),
        )
    ]
    db_session.info["explicit_branch_target"] = branch.id
    db_session.add_all(entities)
    db_session.flush()
    db_session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=entity.project_branch_id,
                entity_id=entity.id,
                entity_type_name="publication",
                namespace_id=namespace.id,
                namespace_name="doi",
                raw_value="10.7300/branch-visible",
                normalized_value="10.7300/branch-visible",
                validation_status=IDENTIFIER_CLAIM_VALID,
            )
            for entity in entities
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="running",
        engine="sql_deterministic",
    )
    db_session.add(run)
    db_session.flush()
    db_session.info.pop("explicit_branch_target")
    other_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="unselected-hard-id-branch",
    )
    db_session.add(other_branch)
    db_session.flush()
    db_session.info["explicit_branch_target"] = other_branch.id
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=other_branch.id,
            from_entity_id=entities[0].id,
            to_entity_id=entities[1].id,
            relationship_type="cites",
        )
    )
    db_session.flush()
    db_session.info.pop("explicit_branch_target")

    with selected_branch_scope(branch.id):
        result = single_hard_identifier_candidates_from_db(
            db_session,
            run=run,
            contract=contract,
            namespace="doi",
            pair_actions={"unrelated": "review"},
            persist_candidates=False,
        )
        populate_hard_identifier_spool(
            db_session,
            run=run,
            contract=contract,
            namespace="doi",
            pair_actions={},
        )
        held_for_review = mark_direct_relationship_collapses(db_session, run=run)

    assert result.stats["candidate_pairs"] == 1
    assert len(result.candidates) == 1
    assert {
        result.candidates[0].source_entity_id,
        result.candidates[0].candidate_entity_id,
    } == {entity.id for entity in entities}
    assert held_for_review == 0
