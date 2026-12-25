"""Identity resolution run inside a branch, before and after a layered merge.

A branch resolves a duplicate pair that lives on Main. Its revisions are
branch-labelled and the branch keeps its own active-revision pointer, so Main
reads its own resolution until the merge. A merge whose branch chain descends
from Main's active revision promotes the chain (``merge_graph_revisions``):
the duplicate resolves to its canonical on Main and the duplicate's
relationships show on the canonical's page. A branch whose chain Main has
moved past is refused by readiness, and a merge that fails after its
pre-flip batches hands the chain back.
"""

from __future__ import annotations

import importlib.util
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import or_, text
from sqlmodel import Session, select

import backend.modules.ontology.identity_resolution as ir
from backend.api.auth.api_key_access import merge_requested_via
from backend.core.auth.base import AuthUser
from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityResolutionContract,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_sync import (
    complete_pending_read_model,
)
from backend.modules.ontology.read_models.revision_entity_lookup import (
    canonical_entity_id_for_entity,
)
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_window_for_entity,
)
from backend.modules.ontology.resolution.branch_resolution_rebase import (
    create_queued_branch_rebase_run,
    rebase_branch_resolution,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.decision_repair import repair_accepted_decision
from backend.modules.project_branches import merge_layered, merge_layered_flip
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.merge_graph_revisions import GraphRevisionsDiverged
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_everything,
    edit_main_entity,
    new_branch,
)
from backend.tests.integration.branches.test_layered_merge_plans import plan_audit
from backend.tests.unit.ontology.test_identity_resolution_revision_activation import _identifier_claims

pytestmark = pytest.mark.integration


@dataclass
class World:
    branch: ProjectBranch
    keeper: Entity
    duplicate: Entity
    created: Entity
    relationship: EntityRelationship
    contract: EntityResolutionContract
    main_revision: uuid.UUID
    branch_head: uuid.UUID


def _person(project: Project, name: str, orcid: str) -> Entity:
    now = datetime.now(timezone.utc)
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="gamma_person",
        canonical_name=name,
        aliases=[],
        properties={"orcid": orcid},
        mention_count=1,
        source_documents=[],
        source_locator={"url": f"https://example.test/{name}"},
        created_at=now,
        updated_at=now,
    )


def _resolve(session: Session, project: Project, contract: EntityResolutionContract) -> uuid.UUID:
    result = ir.run_contract_resolution(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )
    assert result.graph_revision is not None
    session.commit()
    ir.activate_entity_graph_revision(
        session, revision_id=result.graph_revision.id, tenant_id=project.tenant_id
    )
    session.commit()
    return result.graph_revision.id


def _pair(session: Session, project: Project, index: int) -> tuple[Entity, Entity]:
    orcid = f"0000-0002-1825-{index:04d}"
    keeper = _person(project, f"Gamma Keeper {index}", orcid)
    duplicate = _person(project, f"Gamma Duplicate {index}", orcid)
    session.add_all([keeper, duplicate])
    session.flush()
    _identifier_claims(
        session,
        project=project,
        namespace_name="orcid",
        entity_type_name="gamma_person",
        normalized_value=orcid,
        entities=[keeper, duplicate],
    )
    return keeper, duplicate


@pytest.fixture
def world(db_session: Session, project: Project) -> World:
    return _build_world(db_session, project)


def _build_world(db_session: Session, project: Project, *, edit_duplicate: bool = False) -> World:
    """Main holds an unresolved duplicate pair; a branch resolves it and commits.

    ``edit_duplicate`` edits Main's duplicate on the branch first, so the
    branch's resolution names the duplicate's working copy.
    """

    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="gamma_person",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["orcid"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add(contract)
    keeper, duplicate = _pair(db_session, project, 1)
    employer = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Gamma Labs",
        aliases=[],
        properties={},
        source_documents=[],
    )
    db_session.add(employer)
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="works_for",
            display_name="Works for",
            from_entity_type=ENTITY_TYPE_WILDCARD,
            to_entity_type=ENTITY_TYPE_WILDCARD,
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=duplicate.id,
        to_entity_id=employer.id,
        relationship_type="works_for",
    )
    db_session.add(relationship)
    main_revision = ir.ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()

    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        # The branch also ingests a third record of the same person.
        created = _person(project, "Gamma Duplicate 1 (branch)", keeper.properties["orcid"])
        db_session.add(created)
        db_session.flush()
        _identifier_claims(
            db_session,
            project=project,
            namespace_name="orcid",
            entity_type_name="gamma_person",
            normalized_value=keeper.properties["orcid"],
            entities=[created],
        )
        if edit_duplicate:
            edit_main_entity(db_session, duplicate, **duplicate.properties, title="Dr")
        db_session.commit()
        head = _resolve(db_session, project, contract)
    commit_everything(db_session, branch)
    return World(branch, keeper, duplicate, created, relationship, contract, main_revision.id, head)


def _labels(session: Session, table: str, project: Project) -> dict[Any, int]:
    rows = session.execute(
        text(
            f"SELECT project_branch_id, count(*) FROM {table} "
            "WHERE project_id = :project GROUP BY project_branch_id"
        ),
        {"project": project.id},
    ).all()
    return {label: int(count) for label, count in rows}


def _status(session: Session, revision_id: uuid.UUID) -> str:
    return session.execute(
        text("SELECT status FROM entity_graph_revisions WHERE id = :id"), {"id": revision_id}
    ).scalar_one()


def _archived(session: Session, entity_id: uuid.UUID) -> bool:
    return session.execute(
        text("SELECT archived_at IS NOT NULL FROM entities WHERE id = :id"), {"id": entity_id}
    ).scalar_one()


def _main_pointer(session: Session, project: Project) -> uuid.UUID | None:
    return session.execute(
        text("SELECT active_entity_graph_revision_id FROM projects WHERE id = :id"),
        {"id": project.id},
    ).scalar_one()


def _claim(session: Session, branch: ProjectBranch) -> ProjectBranchMergeRun:
    run = enqueue_branch_run(session, branch=branch, action="merge", actor_id=None)
    claimed = claim_branch_run(session, run_id=run.id)
    assert claimed is not None
    return claimed


def _merge(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    run = _claim(session, branch)
    report = execute_branch_run(session, run=run)
    complete_branch_run(session, run=run, lease_token=run.lease_token, report=report)
    session.expire_all()
    return report


def _related_ids(session: Session, entity_id: uuid.UUID) -> set[uuid.UUID]:
    _, rows, _total = canonical_relationship_window_for_entity(session, entity_id, limit=100)
    return {row.relationship_id for row in rows}


def test_branch_resolution_leaves_main_untouched_until_merge(
    db_session: Session, project: Project, world: World
) -> None:
    # Main keeps its own pointer and its own (unresolved) view.
    assert _main_pointer(db_session, project) == world.main_revision
    assert active_entity_graph_revision_id(db_session, project_id=project.id) == (
        world.main_revision
    )
    assert _status(db_session, world.main_revision) == GRAPH_REVISION_ACTIVE
    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.duplicate.id
    # The branch's entity rewrite did not retire Main's row, so Main still
    # shows the duplicate with its relationship.
    assert _archived(db_session, world.duplicate.id) is False
    assert world.relationship.id in _related_ids(db_session, world.duplicate.id)
    # The branch reads its own head, which descends from Main's revision.
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch.active_entity_graph_revision_id == world.branch_head
    with selected_branch_scope(world.branch.id):
        assert active_entity_graph_revision_id(db_session, project_id=project.id) == (
            world.branch_head
        )
        assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id


def test_fast_forward_merge_keeps_canonical_resolution_on_main(
    db_session: Session, project: Project, world: World
) -> None:
    memberships = _labels(db_session, "entity_graph_revision_memberships", project)
    assert memberships.get(world.branch.id)

    report = _merge(db_session, world.branch)

    promoted = report["graph_revisions"]
    assert promoted["head_revision_id"] == str(world.branch_head)
    assert promoted["previous_revision_id"] == str(world.main_revision)
    assert _main_pointer(db_session, project) == world.branch_head
    assert active_entity_graph_revision_id(db_session, project_id=project.id) == (world.branch_head)
    assert _status(db_session, world.main_revision) == GRAPH_REVISION_INACTIVE
    assert _labels(db_session, "entity_graph_revisions", project) == {None: 2}
    assert set(_labels(db_session, "entity_graph_revision_memberships", project)) == {None}
    # The duplicate resolves to one canonical, and its relationship shows on
    # the canonical entity's page.
    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id
    assert world.relationship.id in _related_ids(db_session, world.keeper.id)
    assert canonical_entity_id_for_entity(db_session, world.created.id) == world.keeper.id
    checks = {check["name"]: check for check in report["checks"]["checks"]}
    assert checks["identity_resolution"]["status"] == "passed"

    # Main's entity rows owe the rewrite; the next resolution run applies it.
    # A merge with no signed-in person records no activator.
    assert db_session.get(EntityGraphRevision, world.branch_head).activated_by is None
    assert _archived(db_session, world.duplicate.id) is False
    assert complete_pending_read_model(
        db_session, project_id=project.id, run_progress=None, run_actor_id=None
    )
    db_session.expire_all()
    assert _archived(db_session, world.duplicate.id) is True
    assert _archived(db_session, world.created.id) is True
    assert _archived(db_session, world.keeper.id) is False
    assert world.relationship.id in _related_ids(db_session, world.keeper.id)


def test_signed_in_merge_records_who_activated_mains_resolution(
    db_session: Session, world: World, admin_user: User
) -> None:
    # Main's deferred entity rewrite runs under the activator's authority, so a
    # person's merge must name them or every later run lacks that authority.
    via = merge_requested_via(
        AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name="Merge operator",
        )
    )
    run = enqueue_branch_run(
        db_session,
        branch=world.branch,
        action="merge",
        actor_id=admin_user.id,
        requested_via=via,
    )
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    db_session.expire_all()

    assert report["graph_revisions"]["head_revision_id"] == str(world.branch_head)
    head = db_session.get(EntityGraphRevision, world.branch_head)
    assert head is not None
    assert head.activated_by == admin_user.id


def test_merge_is_refused_when_main_resolved_after_the_branch(
    db_session: Session, project: Project, world: World
) -> None:
    # Main resolves a pair of its own after the branch forked.
    _pair(db_session, project, 2)
    db_session.commit()
    main_head = _resolve(db_session, project, world.contract)
    run = _claim(db_session, world.branch)

    with pytest.raises(ValueError, match="branch checks failed: identity_resolution"):
        execute_branch_run(db_session, run=run)
    db_session.rollback()
    db_session.refresh(run)

    check = next(
        check for check in run.report["checks"]["checks"] if check["name"] == "identity_resolution"
    )
    assert check["status"] == "failed"
    assert "Rebase the branch's resolution onto Main" in check["detail"]
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="refused")
    db_session.expire_all()
    # Neither side lost anything.
    assert _main_pointer(db_session, project) == main_head
    assert _status(db_session, main_head) == GRAPH_REVISION_ACTIVE
    assert _status(db_session, world.branch_head) == GRAPH_REVISION_ACTIVE
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch.active_entity_graph_revision_id == world.branch_head
    assert branch.merged_at is None


def test_rebase_lets_the_branch_merge_after_main_resolved(
    db_session: Session, project: Project, world: World
) -> None:
    # Main resolves a pair of its own after the branch forked, so the
    # branch's chain no longer builds on Main's head.
    keeper_2, duplicate_2 = _pair(db_session, project, 2)
    db_session.commit()
    main_head = _resolve(db_session, project, world.contract)
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch is not None

    with selected_branch_scope(branch.id):
        rebased = rebase_branch_resolution(db_session, branch=branch, actor_id=None)
        db_session.commit()
        # The rebase starts from Main's head and keeps the branch's merges.
        assert rebased.revision.parent_revision_id == main_head
        assert rebased.rebased_from_revision_id == world.branch_head
        assert rebased.replayed_decision_count > 0
        assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id
        assert canonical_entity_id_for_entity(db_session, world.created.id) == world.keeper.id
        assert canonical_entity_id_for_entity(db_session, duplicate_2.id) == keeper_2.id
    # Main is untouched until the merge.
    assert _main_pointer(db_session, project) == main_head

    report = _merge(db_session, world.branch)

    assert report["graph_revisions"]["head_revision_id"] == str(rebased.revision.id)
    assert report["graph_revisions"]["previous_revision_id"] == str(main_head)
    assert _main_pointer(db_session, project) == rebased.revision.id
    # Main now holds both sides' merges.
    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id
    assert canonical_entity_id_for_entity(db_session, duplicate_2.id) == keeper_2.id


def test_rebase_lets_a_branch_merge_after_a_repair_on_the_branch(
    db_session: Session, project: Project, world: World
) -> None:
    # A repair restates the branch's graph without a parent, so its chain
    # ends at a branch root and no longer meets Main's head.
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch is not None
    with selected_branch_scope(branch.id):
        decision = db_session.exec(
            select(EntityResolutionDecision)
            .where(EntityResolutionDecision.project_id == project.id)
            .where(EntityResolutionDecision.status == "accepted")
            .where(
                or_(
                    EntityResolutionDecision.source_entity_id == world.created.id,
                    EntityResolutionDecision.candidate_entity_id == world.created.id,
                )
            )
        ).first()
        assert decision is not None
        repaired = repair_accepted_decision(
            db_session,
            decision_id=decision.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            note="different person",
        )
        db_session.commit()
        assert repaired.revision.parent_revision_id is None
    run = _claim(db_session, world.branch)
    with pytest.raises(ValueError, match="branch checks failed: identity_resolution"):
        execute_branch_run(db_session, run=run)
    db_session.rollback()
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="refused")

    with selected_branch_scope(branch.id):
        rebased = rebase_branch_resolution(db_session, branch=branch, actor_id=None)
        db_session.commit()
        assert rebased.revision.parent_revision_id == world.main_revision
        # The repair holds: the split record stays its own.
        assert canonical_entity_id_for_entity(db_session, world.created.id) == world.created.id
        assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id

    report = _merge(db_session, world.branch)

    assert report["graph_revisions"]["head_revision_id"] == str(rebased.revision.id)
    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id
    assert canonical_entity_id_for_entity(db_session, world.created.id) == world.created.id


def test_rebase_keeps_a_branch_split_of_a_merge_main_holds(
    db_session: Session, project: Project, world: World
) -> None:
    # The branch splits a merge Main's graph holds. Rebasing onto Main inherits
    # Main's merges, so the split has to survive the rebase, not be undone.
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch is not None
    with selected_branch_scope(branch.id):
        decision = db_session.exec(
            select(EntityResolutionDecision)
            .where(EntityResolutionDecision.project_id == project.id)
            .where(EntityResolutionDecision.status == "accepted")
            .where(
                or_(
                    EntityResolutionDecision.source_entity_id == world.duplicate.id,
                    EntityResolutionDecision.candidate_entity_id == world.duplicate.id,
                )
            )
        ).first()
        assert decision is not None
        repair_accepted_decision(
            db_session,
            decision_id=decision.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            note="different organization",
        )
        db_session.commit()
        assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.duplicate.id

        rebased = rebase_branch_resolution(db_session, branch=branch, actor_id=None)
        db_session.commit()
        assert rebased.revision.parent_revision_id == world.main_revision
        assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.duplicate.id

    _merge(db_session, world.branch)

    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.duplicate.id


def test_rebase_is_refused_when_the_branch_already_builds_on_main(
    db_session: Session, project: Project, world: World
) -> None:
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch is not None
    with selected_branch_scope(branch.id):
        with pytest.raises(InvalidResolutionDecisionError, match="already builds on Main"):
            create_queued_branch_rebase_run(db_session, branch=branch, actor_id=None)


def test_rebase_is_refused_while_the_branch_is_merging(
    db_session: Session, project: Project, world: World
) -> None:
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch is not None
    branch.status = "merging"
    with selected_branch_scope(branch.id):
        with pytest.raises(InvalidResolutionDecisionError, match="branch is merging"):
            create_queued_branch_rebase_run(db_session, branch=branch, actor_id=None)
        with pytest.raises(InvalidResolutionDecisionError, match="branch is merging"):
            rebase_branch_resolution(db_session, branch=branch, actor_id=None)


def test_failed_flip_restores_the_branch_chain(
    db_session: Session, project: Project, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    before_revisions = _labels(db_session, "entity_graph_revisions", project)
    before_memberships = _labels(db_session, "entity_graph_revision_memberships", project)

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("flip failed after the revisions were promoted")

    # After flip_graph_revisions ran inside the flip transaction.
    monkeypatch.setattr(merge_layered_flip, "relabel_by_reference", fail)
    run = _claim(db_session, world.branch)
    with pytest.raises(RuntimeError, match="flip failed"):
        execute_branch_run(db_session, run=run)
    db_session.rollback()
    db_session.refresh(run)
    # The pre-flip batch had committed Main-labelled memberships.
    assert set(_labels(db_session, "entity_graph_revision_memberships", project)) == {None}

    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="flip failed")
    db_session.expire_all()

    assert _labels(db_session, "entity_graph_revisions", project) == before_revisions
    assert _labels(db_session, "entity_graph_revision_memberships", project) == (before_memberships)
    assert _main_pointer(db_session, project) == world.main_revision
    assert _status(db_session, world.main_revision) == GRAPH_REVISION_ACTIVE
    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.duplicate.id
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch.status == "active"
    assert branch.active_entity_graph_revision_id == world.branch_head
    with selected_branch_scope(world.branch.id):
        assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id

    # The handed-back branch merges cleanly afterwards.
    monkeypatch.undo()
    _merge(db_session, world.branch)
    assert _main_pointer(db_session, project) == world.branch_head
    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id


def test_graph_revision_head_is_found_for_a_branch_without_a_pointer(
    db_session: Session, project: Project, world: World
) -> None:
    """A branch that resolved before branch pointers existed still fast-forwards."""

    db_session.execute(
        text("UPDATE project_branches SET active_entity_graph_revision_id = NULL WHERE id = :id"),
        {"id": world.branch.id},
    )
    db_session.commit()
    _merge(db_session, world.branch)
    assert _main_pointer(db_session, project) == world.branch_head
    assert db_session.get(EntityGraphRevision, world.branch_head).project_branch_id is None


def test_memberships_naming_a_working_copy_resolve_its_main_row(
    db_session: Session, project: Project
) -> None:
    world = _build_world(db_session, project, edit_duplicate=True)
    working = db_session.execute(
        text(
            "SELECT resource_id FROM project_branch_changes WHERE branch_id = :branch "
            "AND logical_resource_id = :main AND resource_id <> logical_resource_id"
        ),
        {"branch": world.branch.id, "main": world.duplicate.id},
    ).scalar_one()
    named = db_session.execute(
        text(
            "SELECT count(*) FROM entity_graph_revision_memberships "
            "WHERE revision_id = :head AND member_entity_id = :working"
        ),
        {"head": world.branch_head, "working": working},
    ).scalar_one()
    assert named == 1

    # Give the plan audit a table large enough to distinguish a bounded
    # revision lookup from a whole-index scan of an almost empty fixture.
    db_session.execute(
        text(
            "WITH revision AS ("
            "INSERT INTO entity_graph_revisions "
            "(id, tenant_id, project_id, revision_number, status, source_kind, "
            "metadata_json, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :tenant, :project, 10000, 'inactive', "
            "'baseline', '{}'::jsonb, now(), now()) RETURNING id"
            ") INSERT INTO entity_graph_revision_memberships "
            "(id, tenant_id, project_id, revision_id, member_entity_id, "
            "membership_status, entity_snapshot, created_at, updated_at) "
            "SELECT gen_random_uuid(), :tenant, :project, revision.id, "
            "gen_random_uuid(), 'active', '{}'::jsonb, now(), now() "
            "FROM revision, generate_series(1, 1000)"
        ),
        {"tenant": project.tenant_id, "project": project.id},
    )
    analyze_table(db_session, "entity_graph_revision_memberships")

    with plan_audit(db_session) as audit:
        report = _merge(db_session, world.branch)

    # The chain's statements reach memberships through indexes.
    assert "merge_graph_revisions" in audit.modules
    chain = [line for line in audit.violations if line.startswith("merge_graph_revisions:")]
    assert not chain, "\n".join(chain)
    assert report["graph_revisions"]["remapped_memberships"] >= 1
    # The head's persisted effective set was rebuilt: it names Main rows only.
    effective = db_session.execute(
        text(
            "SELECT member_entity_id, canonical_entity_id FROM entity_graph_effective_memberships "
            "WHERE revision_id = :head"
        ),
        {"head": world.branch_head},
    ).all()
    assert effective
    assert all(working not in row for row in effective)
    assert (world.duplicate.id, world.keeper.id) in {tuple(row) for row in effective}
    assert db_session.execute(
        text(
            "SELECT membership_count FROM entity_graph_effective_membership_completions "
            "WHERE revision_id = :head"
        ),
        {"head": world.branch_head},
    ).scalar_one() == len(effective)
    assert db_session.get(ProjectBranch, world.branch.id).active_entity_graph_revision_id is None
    assert canonical_entity_id_for_entity(db_session, world.duplicate.id) == world.keeper.id
    assert world.relationship.id in _related_ids(db_session, world.keeper.id)
    assert db_session.get(Entity, world.duplicate.id).properties["title"] == "Dr"


def test_flip_refuses_when_main_resolution_moved_after_readiness(
    db_session: Session, project: Project, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Readiness recorded a different Main revision than the one the flip finds.
    real = merge_layered.plan_graph_revisions

    def moved_base(session: Session, branch: ProjectBranch) -> tuple[dict, dict | None]:
        check, planned = real(session, branch)
        assert planned is not None
        return check, {**planned, "base": str(uuid.uuid4())}

    monkeypatch.setattr(merge_layered, "plan_graph_revisions", moved_base)
    run = _claim(db_session, world.branch)
    with pytest.raises(GraphRevisionsDiverged, match="re-run identity resolution"):
        execute_branch_run(db_session, run=run)
    db_session.rollback()
    db_session.refresh(run)
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="diverged")
    db_session.expire_all()

    assert _main_pointer(db_session, project) == world.main_revision
    assert _status(db_session, world.main_revision) == GRAPH_REVISION_ACTIVE
    # Handed back: the memberships carry the branch label again.
    assert set(_labels(db_session, "entity_graph_revision_memberships", project)) == {
        world.branch.id
    }
    assert db_session.get(ProjectBranch, world.branch.id).status == "active"


def test_migration_hands_a_leaked_pointer_back_to_its_branch(
    db_session: Session, project: Project, world: World
) -> None:
    """Before branch pointers, a branch activation moved Main's pointer to its revision."""

    path = Path(__file__).parents[3] / "migrations/versions/0611_branch_active_graph_revision.py"
    spec = importlib.util.spec_from_file_location("branch_pointer_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    db_session.execute(
        text("UPDATE project_branches SET active_entity_graph_revision_id = NULL WHERE id = :id"),
        {"id": world.branch.id},
    )
    db_session.execute(
        text("UPDATE projects SET active_entity_graph_revision_id = :head WHERE id = :id"),
        {"head": world.branch_head, "id": project.id},
    )
    db_session.commit()
    assert active_entity_graph_revision_id(db_session, project_id=project.id) is None

    for statement in migration.REPAIR_LEAKED_POINTERS:
        db_session.execute(text(statement))
    db_session.commit()
    db_session.expire_all()

    assert _main_pointer(db_session, project) == world.main_revision
    branch = db_session.get(ProjectBranch, world.branch.id)
    assert branch.active_entity_graph_revision_id == world.branch_head
