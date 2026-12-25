"""Compaction preserves claim coverage while ordinary updates invalidate it."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution_identity import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import ProjectMainMember, ProjectMainMemberLayer
from backend.models.projects.projects import Project
from backend.tests.support.main_compaction import compact

pytestmark = pytest.mark.integration

CLAIMS = (("one", "a"), ("one", "b"), ("two", "c"), ("two", "c"), ("main", "d"))


def _project(session: Session, owner: User, name: str) -> Project:
    project = Project(tenant_id=owner.tenant_id, name=name, owner_id=owner.id)
    session.add(project)
    session.commit()
    return project


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"member-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    session.add(branch)
    session.commit()
    return branch


def _join_main(session: Session, project: Project, branch: ProjectBranch) -> None:
    branch.status = "merged"
    session.add(branch)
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
    session.add_all([commit, run])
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


def _scenario(session: Session, owner: User, name: str) -> tuple[Project, ProjectBranch, dict]:
    """A layered member whose entities carry valid identifier claims."""

    project = _project(session, owner, name)
    member = _branch(session, project)
    labels: dict[Any, str] = {project.id: "project", project.tenant_id: "tenant"}
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id, name=f"ns_{uuid.uuid4().hex[:8]}", display_name="Players"
    )
    session.add(namespace)
    session.flush()
    labels[namespace.id] = "namespace"
    entities = {}
    for entity_name in ("one", "two", "main"):
        scope = selected_branch_scope(None if entity_name == "main" else member.id)
        with scope:
            entity = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=None if entity_name == "main" else member.id,
                entity_type="player",
                canonical_name=entity_name,
            )
            session.add(entity)
            session.flush()
        entities[entity_name] = entity
        labels[entity.id] = entity_name
    for index, (entity_name, value) in enumerate(CLAIMS):
        with selected_branch_scope(None if entity_name == "main" else member.id):
            claim = EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=None if entity_name == "main" else member.id,
                entity_id=entities[entity_name].id,
                entity_type_name="player",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=value.upper(),
                normalized_value=value,
                validation_status="valid",
            )
            session.add(claim)
            session.flush()
        labels[claim.id] = f"claim_{index}"
    session.commit()
    _join_main(session, project, member)
    return project, member, labels


def test_compaction_does_not_invalidate_claim_coverage(
    db_session: Session, admin_user: User
) -> None:
    project, member, _labels = _scenario(db_session, admin_user, "coverage")

    def generations() -> int:
        return db_session.execute(
            text(
                "SELECT count(*) FROM entity_resolution_claim_coverage_generations "
                "WHERE project_id = :p"
            ),
            {"p": project.id},
        ).scalar_one()

    before = generations()
    compact(db_session, member.id)
    assert generations() == before
    db_session.execute(
        text("UPDATE entities SET canonical_name = 'renamed' WHERE project_id = :p"),
        {"p": project.id},
    )
    assert generations() == before + 1
