"""A Main row's fingerprint does not depend on its branch label (invariant I4).

A membership merge leaves a member branch's rows labelled with that branch;
compaction later relabels them to NULL. Fingerprints recorded against those
rows (fork points, divergence checks, rebase) must hold across the relabel, so
a Main-owned row is fingerprinted with the label an unlabelled Main row carries
(docs/architecture/project-branch-layered-main.md).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import inspect, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import _fingerprint_value as fingerprint_value
from backend.core.ontology.branch_fingerprint import (
    scoped_object_fingerprint,
    scoped_object_snapshot,
    snapshot_fingerprint,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.contract_tables import MAIN_NAMESPACE_ID
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import ProjectMainMember, ProjectMainMemberLayer
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_checks import NAMED_MODELS
from backend.modules.project_branches.branch_conflicts import divergence_conflicts
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.rebase import rebase_branch_edits

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _membership_session(monkeypatch: pytest.MonkeyPatch, session_factory) -> None:
    import backend.core.db.session as db_session_module
    import backend.core.ontology.branch_visibility as branch_visibility

    monkeypatch.setattr(db_session_module, "_session_factory", session_factory)
    monkeypatch.setattr(branch_visibility, "_process_members", None)


def _raw_fingerprint(row: Any) -> str:
    """The fingerprint as computed before labels were canonicalized."""

    return snapshot_fingerprint(
        {
            attribute.key: fingerprint_value(getattr(row, attribute.key))
            for attribute in inspect(row).mapper.column_attrs
            if attribute.key not in {"created_at", "updated_at"}
        }
    )


def _branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"{name}-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _join_main(session: Session, project: Project, branch: ProjectBranch) -> None:
    branch.status = "merged"
    commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="merge",
        tree_fingerprint="f",
        seq=1,
    )
    run = ProjectBranchMergeRun(
        tenant_id=project.tenant_id, project_id=project.id, branch_id=branch.id, action="merge"
    )
    session.add_all([branch, commit, run])
    session.flush()
    session.add(
        ProjectMainMember(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            merge_run_id=run.id,
            commit_id=commit.id,
            joined_at=datetime.now(timezone.utc),
        )
    )
    session.flush()
    session.add(ProjectMainMemberLayer(tenant_id=project.tenant_id, branch_id=branch.id))
    session.commit()


def _compact(session: Session, table: str, row_id: uuid.UUID) -> None:
    """Relabel one member row to NULL, as compaction does."""

    session.exec(
        text(f"UPDATE {table} SET project_branch_id = NULL WHERE id = :id").bindparams(id=row_id)
    )
    session.commit()
    session.expire_all()


def _property_value(session: Session, project: Project, owner: uuid.UUID | None) -> uuid.UUID:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="player",
        canonical_name=f"Player {uuid.uuid4().hex[:6]}",
    )
    session.add(entity)
    session.commit()
    row_id = uuid.uuid4()
    # Raw SQL: seeding a branch's rows from Main scope must bypass the guards.
    session.exec(
        text(
            """
            INSERT INTO ontology_property_values
                (id, created_at, updated_at, tenant_id, project_id, project_branch_id,
                 target_kind, entity_id, property_name, value_type, raw_text,
                 value_text, parse_status)
            VALUES (:id, now(), now(), :tenant, :project, :owner, 'entity', :entity,
                    'height', 'string', '2m', '2m', 'parsed')
            """
        ).bindparams(
            id=row_id,
            tenant=project.tenant_id,
            project=project.id,
            owner=owner,
            entity=entity.id,
        )
    )
    session.commit()
    return row_id


def _load(session: Session, model: Any, row_id: uuid.UUID) -> Any:
    return session.exec(
        select(model)
        .where(col(model.id) == row_id)
        .execution_options(include_all_project_branches=True)
    ).one()


def test_unlabelled_main_rows_keep_every_stored_fingerprint(
    db_session: Session, project: Project
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        properties={"role": "founder"},
    )
    db_session.add(entity)
    db_session.commit()
    value = _load(db_session, OntologyPropertyValue, _property_value(db_session, project, None))
    assertion = TabularRelationshipAssertion(
        branch_scope_id=MAIN_NAMESPACE_ID,
        project_branch_id=None,
        assertion_id=uuid.uuid4(),
        evidence_id=uuid.uuid4(),
        contribution_key="k",
        entity_tabular_contribution_id=uuid.uuid4(),
        relationship_id=uuid.uuid4(),
    )

    for row in (entity, value, assertion):
        assert scoped_object_fingerprint(row) == _raw_fingerprint(row)


def test_a_member_row_hashes_as_it_will_after_compaction(
    db_session: Session, project: Project
) -> None:
    member = _branch(db_session, project, "member")
    row_id = _property_value(db_session, project, member.id)
    labelled = _load(db_session, OntologyPropertyValue, row_id)
    branch_fingerprint = scoped_object_fingerprint(labelled)
    assert scoped_object_snapshot(labelled)["project_branch_id"] == str(member.id)

    _join_main(db_session, project, member)
    labelled = _load(db_session, OntologyPropertyValue, row_id)
    member_fingerprint = scoped_object_fingerprint(labelled)
    assert scoped_object_snapshot(labelled)["project_branch_id"] is None
    assert member_fingerprint != branch_fingerprint
    assert member_fingerprint != _raw_fingerprint(labelled)

    _compact(db_session, "ontology_property_values", row_id)
    compacted = _load(db_session, OntologyPropertyValue, row_id)
    assert compacted.project_branch_id is None
    assert scoped_object_fingerprint(compacted) == member_fingerprint
    assert _raw_fingerprint(compacted) == member_fingerprint


def test_a_member_row_namespace_column_hashes_as_main(
    db_session: Session, project: Project
) -> None:
    member = _branch(db_session, project, "member-namespace")
    _join_main(db_session, project, member)
    shared = {
        "assertion_id": uuid.uuid4(),
        "evidence_id": uuid.uuid4(),
        "contribution_key": "k",
        "entity_tabular_contribution_id": uuid.uuid4(),
        "relationship_id": uuid.uuid4(),
    }
    main = TabularRelationshipAssertion(
        branch_scope_id=MAIN_NAMESPACE_ID, project_branch_id=None, **shared
    )
    labelled = TabularRelationshipAssertion(
        branch_scope_id=member.id, project_branch_id=member.id, **shared
    )
    with db_session.no_autoflush:
        # Pending in the session so membership can be read; never flushed.
        db_session.add(labelled)
        try:
            assert scoped_object_fingerprint(labelled) == scoped_object_fingerprint(main)
        finally:
            db_session.expunge(labelled)
    # Detached rows still resolve Main membership through the configured session.
    assert scoped_object_snapshot(labelled)["branch_scope_id"] == str(MAIN_NAMESPACE_ID)
    assert scoped_object_fingerprint(labelled) == scoped_object_fingerprint(main)


def test_branch_rows_keep_their_label(db_session: Session, project: Project) -> None:
    member = _branch(db_session, project, "joined")
    _join_main(db_session, project, member)
    other = _branch(db_session, project, "other")
    row = _load(db_session, OntologyPropertyValue, _property_value(db_session, project, other.id))

    assert scoped_object_snapshot(row)["project_branch_id"] == str(other.id)
    assert scoped_object_fingerprint(row) == _raw_fingerprint(row)


def test_a_fork_of_a_member_row_survives_compaction(db_session: Session, project: Project) -> None:
    """A later branch's recorded branch point stays valid once compaction relabels Main."""

    # Entities are Main by membership for a layered merge's member.
    member = _branch(db_session, project, "member-entity")
    with selected_branch_scope(member.id):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=member.id,
            entity_type="person",
            canonical_name="Grace",
            properties={"role": "admiral"},
        )
        db_session.add(entity)
        db_session.commit()
        entity_id = entity.id
    _join_main(db_session, project, member)

    later = _branch(db_session, project, "later")
    with selected_branch_scope(later.id):
        main = _load(db_session, Entity, entity_id)
        working = ensure_working_copy(
            db_session, main, resource_kind="entity", display_name="Grace"
        )
        working.properties = {"role": "admiral", "language": "COBOL"}
        db_session.add(working)
        db_session.commit()
        working_id = working.id

    _compact(db_session, "entities", entity_id)
    compacted = _load(db_session, Entity, entity_id)
    change = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == later.id)
        .where(ProjectBranchChange.resource_id == working_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert change.logical_resource_id == entity_id
    assert change.details["base_snapshot"]["project_branch_id"] is None
    assert change.details["base_fingerprint"] == scoped_object_fingerprint(compacted)
    assert change.details["base_fingerprint"] == _raw_fingerprint(compacted)

    with selected_branch_scope(later.id):
        assert divergence_conflicts(db_session, later, [change], NAMED_MODELS) == []
        outcomes = rebase_branch_edits(
            db_session, branch=later, named_models=NAMED_MODELS, actor_id=None
        )
    assert all(outcome.reason is None and not outcome.conflicted for outcome in outcomes)
    assert not any(outcome.rebased for outcome in outcomes)
