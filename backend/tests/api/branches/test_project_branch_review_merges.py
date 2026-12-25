"""A branch review shows what identity resolution merged on the branch.

A merged-away record keeps its ledger row, so without these facts a review
listed it as an ordinary created record and the survivor showed nothing. Each
entity change now names its survivor or counts what it absorbed, a ``merged``
filter finds every merged-away record across pages, and the review states the
whole view's merge count.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.modules.ontology.identity_resolution as ir
from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphEffectiveMembershipCompletion,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.modules.project_branches.branches import record_branch_change
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = pytest.mark.integration

SURVIVOR = "Lakeshore Tech Bulldogs"
LONE = "Grambling State Tigers"


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Resolve teams")
    db_session.add(branch)
    db_session.flush()
    return branch


def _entity(db_session: Session, project: Project, branch: ProjectBranch, name: str) -> uuid.UUID:
    with branch_scope(branch.id):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="organization",
            canonical_name=name,
            aliases=[],
            properties={},
        )
        db_session.add(entity)
        db_session.flush()
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=entity.id,
            display_name=name,
        )
    return entity.id


def _merge(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
    survivor: uuid.UUID,
    members: list[uuid.UUID],
    *,
    activate: bool,
) -> None:
    """Point the branch at a revision that merges ``members`` into ``survivor``.

    ``activate`` runs the real activation, which archives the members and
    persists the revision's effective set (the indexed read path). Without it
    the revision holds only its membership deltas (the walked read path).
    """
    with branch_scope(branch.id):
        revision = EntityGraphRevision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_number=1,
            status=GRAPH_REVISION_INACTIVE if activate else GRAPH_REVISION_ACTIVE,
            project_branch_id=branch.id,
            source_kind="test",
            metadata_json={},
        )
        db_session.add(revision)
        db_session.flush()
        for member in members:
            db_session.add(
                EntityGraphRevisionMembership(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    revision_id=revision.id,
                    canonical_entity_id=survivor,
                    member_entity_id=member,
                    membership_status="merged",
                )
            )
        db_session.flush()
        if activate:
            ir.activate_entity_graph_revision(
                db_session, revision_id=revision.id, tenant_id=project.tenant_id
            )
        else:
            branch.active_entity_graph_revision_id = revision.id
            db_session.add(branch)
        db_session.flush()


def _seed(
    db_session: Session, project: Project, viewer: User, merged: int, *, activate: bool = False
) -> tuple[ProjectBranch, uuid.UUID, list[uuid.UUID], uuid.UUID]:
    branch = _branch(db_session, project)
    survivor = _entity(db_session, project, branch, SURVIVOR)
    members = [
        _entity(db_session, project, branch, f"Lakeshore Tech {index}") for index in range(merged)
    ]
    lone = _entity(db_session, project, branch, LONE)
    _merge(db_session, project, branch, survivor, members, activate=activate)
    add_member(
        db_session,
        project_id=project.id,
        user_id=viewer.id,
        role="editor",
        added_by=project.owner_id,
    )
    db_session.commit()
    return branch, survivor, members, lone


def _review(client: TestClient, branch: ProjectBranch, **params: object) -> dict:
    response = client.get(f"/api/admin/pipelines/branches/{branch.id}/changes", params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("activate", [False, True], ids=["revision_deltas", "activated"])
def test_review_names_the_survivor_of_a_merged_record_and_counts_what_it_absorbed(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
    activate: bool,
) -> None:
    branch, survivor, members, lone = _seed(
        db_session, project, normal_user, merged=2, activate=activate
    )
    db_session.refresh(branch)
    certified = db_session.exec(
        select(EntityGraphEffectiveMembershipCompletion).where(
            EntityGraphEffectiveMembershipCompletion.revision_id
            == branch.active_entity_graph_revision_id
        )
    ).first()
    assert (certified is not None) is activate

    body = _review(user_client, branch)

    rows = {row["resource_id"]: row for row in body["changes"]}
    survivor_change = rows[str(survivor)]
    for member in members:
        assert rows[str(member)]["change_type"] == "created"
        assert rows[str(member)]["merge"] == {
            "merged_into": {
                "entity_id": str(survivor),
                "display_name": SURVIVOR,
                "change_id": survivor_change["id"],
            },
            "merged_into_hidden": False,
            "absorbed_count": 0,
        }
    assert survivor_change["merge"] == {
        "merged_into": None,
        "merged_into_hidden": False,
        "absorbed_count": 2,
    }
    assert rows[str(lone)]["merge"] is None
    assert body["merged_changes"] == 2


def test_merged_filter_returns_every_merged_record_across_pages(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch, survivor, members, lone = _seed(db_session, project, normal_user, merged=5)

    seen: list[str] = []
    offset = 0
    while True:
        body = _review(user_client, branch, merged="true", limit=2, offset=offset)
        assert body["merged_changes"] == 5
        assert len(body["changes"]) <= 2
        seen.extend(row["resource_id"] for row in body["changes"])
        if not body["has_more"]:
            break
        offset += 2

    assert sorted(seen) == sorted(str(member) for member in members)
    assert str(survivor) not in seen
    assert str(lone) not in seen


def test_a_branch_without_merges_reports_none(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    branch = _branch(db_session, project)
    lone = _entity(db_session, project, branch, LONE)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    db_session.commit()

    body = _review(user_client, branch)
    filtered = _review(user_client, branch, merged="true")

    assert [row["resource_id"] for row in body["changes"]] == [str(lone)]
    assert body["changes"][0]["merge"] is None
    assert body["merged_changes"] == 0
    assert filtered["changes"] == []


@pytest.mark.parametrize("activate", [False, True], ids=["revision_deltas", "activated"])
def test_a_survivor_the_reader_cannot_open_is_not_named(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
    activate: bool,
) -> None:
    branch, survivor, members, _ = _seed(
        db_session, project, normal_user, merged=1, activate=activate
    )
    defined = define_dimension(db_session, project, "staff_only", ["executive"])
    restrict_entity(db_session, defined, survivor, "executive")
    db_session.commit()

    response = user_client.get(
        f"/api/admin/pipelines/branches/{branch.id}/changes", params={"merged": "true"}
    )

    assert response.status_code == 200, response.text
    (row,) = response.json()["changes"]
    assert row["resource_id"] == str(members[0])
    assert row["merge"] == {
        "merged_into": None,
        "merged_into_hidden": True,
        "absorbed_count": 0,
    }
    assert SURVIVOR not in response.text
    assert str(survivor) not in response.text
