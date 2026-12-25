from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    EntityGraphEffectiveMembership,
    EntityGraphRevision,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge, upstream_of
from backend.modules.ontology.identity_resolution import (
    IdentityResolutionError,
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.revisions.revision_lifecycle import (
    revision_manifest_source_decision_ids,
)
from backend.modules.ontology.record_rendering import render_entity
from backend.tests.api.apps.asset_lineage_helpers import seed_document
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.support.guest_access import define_dimension, grant_principal


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _accepted_decision(
    session: Session,
    project: Project,
    keeper: Entity,
    member: Entity,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=keeper.entity_type,
        pair_key=":".join(sorted((str(keeper.id), str(member.id)))),
        source_entity_id=keeper.id,
        candidate_entity_id=member.id,
        source_entity_snapshot={"id": str(keeper.id)},
        candidate_entity_snapshot={"id": str(member.id)},
        source_kind="test",
        evidence_label="same_entity",
        evidence_value="1",
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        winner_entity_id=keeper.id,
        retired_entity_id=member.id,
        resolved_outcome="same_entity",
    )
    session.add(decision)
    session.flush()
    return decision


def test_manual_merge_returns_complete_decision_history_and_keeper(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, "Canonical manual person")
    duplicate = _entity(db_session, project, "Earlier manual person")
    keeper_text = "Complete keeper evidence " * 100
    duplicate_text = "Complete duplicate evidence " * 100
    keeper.properties = {"description": keeper_text}
    duplicate.properties = {"description": duplicate_text}
    db_session.add_all([keeper, duplicate])
    db_session.commit()
    keeper_id, duplicate_id = str(keeper.id), str(duplicate.id)

    scope_headers = {"X-Tenant-Id": str(project.tenant_id)}
    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/manual-merge",
        headers=scope_headers,
        json={
            "project_id": str(project.id),
            "keeper_entity_id": keeper_id,
            "duplicate_entity_id": duplicate_id,
            "note": "Confirmed from the complete source evidence",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"decision", "merge_history", "keeper_entity_id", "retired_entity_id"}
    assert body["keeper_entity_id"] == keeper_id
    assert body["retired_entity_id"] == duplicate_id
    decision, history = body["decision"], body["merge_history"]
    assert decision["status"] == RESOLUTION_DECISION_ACCEPTED
    assert decision["project_id"] == str(project.id)
    assert decision["tenant_id"] == str(project.tenant_id)
    assert decision["winner_entity_id"] == keeper_id
    assert decision["retired_entity_id"] == duplicate_id
    # The duplicate is archived behind a membership, not deleted, so the
    # decision still names it.
    assert decision["source_entity_id"] == duplicate_id
    assert decision["candidate_entity_id"] == keeper_id
    assert decision["source_entity_snapshot"]["id"] == duplicate_id
    assert decision["candidate_entity_snapshot"]["id"] == keeper_id
    assert history["decision_id"] == decision["id"]
    assert history["project_id"] == str(project.id)
    assert history["tenant_id"] == str(project.tenant_id)
    assert history["keeper_entity_id"] == keeper_id
    assert history["retired_entity_id"] == duplicate_id
    assert history["keeper_entity_snapshot_before"]["properties"]["description"] == keeper_text
    assert history["retired_entity_snapshot_before"]["properties"]["description"] == duplicate_text
    assert history["keeper_entity_snapshot_after"]["canonical_name"] == keeper.canonical_name
    assert history["merged_by"] is not None
    assert history["merged_at"] and history["created_at"] and history["updated_at"]
    assert isinstance(history["relationship_rebase_summary"], dict)
    assert isinstance(history["profile_rebase_summary"], dict)

    history_path = f"/api/admin/entity-resolution-decisions/{decision['id']}/history"
    assert admin_client.get(history_path).status_code == 404
    saved = admin_client.get(history_path, headers=scope_headers)
    assert saved.status_code == 200, saved.text
    assert saved.json() == [history]
    db_session.expire_all()
    persisted = db_session.get(EntityResolutionDecision, uuid.UUID(decision["id"]))
    assert persisted is not None and persisted.status == RESOLUTION_DECISION_ACCEPTED
    assert persisted.winner_entity_id == uuid.UUID(keeper_id)


def test_manual_merge_bulk_activates_every_selected_duplicate(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, "Canonical person")
    duplicate = _entity(db_session, project, "Duplicate root")
    second_duplicate = _entity(db_session, project, "Second duplicate root")
    keeper_member = _entity(db_session, project, "Canonical member")
    duplicate_member = _entity(db_session, project, "Duplicate member")
    component_decisions = [
        _accepted_decision(db_session, project, keeper, keeper_member),
        _accepted_decision(db_session, project, duplicate, duplicate_member),
    ]
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[decision.id for decision in component_decisions],
    )
    activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/manual-merge-bulk",
        json={
            "project_id": str(project.id),
            "keeper_entity_id": str(keeper.id),
            "duplicate_entity_ids": [str(duplicate.id), str(second_duplicate.id)],
            "canonical_name": "Canonical person",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["retired_entity_ids"] == [str(duplicate.id), str(second_duplicate.id)]
    db_session.expire_all()
    active_revision = db_session.get(
        EntityGraphRevision,
        db_session.get(Project, project.id).active_entity_graph_revision_id,  # type: ignore[union-attr]
    )
    assert active_revision is not None
    assert set(revision_manifest_source_decision_ids(active_revision)) == {
        uuid.UUID(decision_id) for decision_id in body["decision_ids"]
    }
    inherited_member = db_session.exec(
        select(EntityGraphEffectiveMembership).where(
            EntityGraphEffectiveMembership.revision_id == active_revision.id,
            EntityGraphEffectiveMembership.member_entity_id == duplicate_member.id,
        )
    ).one()
    assert inherited_member.canonical_entity_id == uuid.UUID(body["keeper_entity_id"])


def test_manual_merge_bulk_returns_and_updates_branch_keeper(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    keeper = _entity(db_session, project, "Main keeper")
    duplicate = _entity(db_session, project, "Main duplicate")
    duplicate.properties = {"restricted_value": "Retained evidence"}
    db_session.flush()
    keys = define_dimension(db_session, project, "manual_merge", ["staff"])
    _protect_property(db_session, keys, duplicate, "restricted_value", "staff")
    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "staff")
    source = seed_document(db_session, project, "branch-merge-source.txt")
    keeper_source = seed_document(db_session, project, "branch-keeper-source.txt")
    record_edge(
        db_session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=source.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=duplicate.id,
        edge_type="produces",
        edge_metadata={"entity_id": str(duplicate.id)},
    )
    record_edge(
        db_session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=keeper_source.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=keeper.id,
        edge_type="produces",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="manual-merge-branch",
    )
    db_session.add(branch)
    db_session.commit()

    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/manual-merge-bulk",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
        json={
            "project_id": str(project.id),
            "keeper_entity_id": str(keeper.id),
            "duplicate_entity_ids": [str(duplicate.id)],
            "canonical_name": "Branch keeper",
        },
    )

    assert response.status_code == 200, response.text
    branch_keeper_id = uuid.UUID(response.json()["keeper_entity_id"])
    assert branch_keeper_id != keeper.id
    db_session.expire_all()
    main_keeper = db_session.get(Entity, keeper.id)
    branch_keeper = db_session.exec(
        select(Entity)
        .where(Entity.id == branch_keeper_id)
        .execution_options(include_all_project_branches=True)
    ).one_or_none()
    assert main_keeper is not None
    assert main_keeper.canonical_name == "Main keeper"
    assert branch_keeper is not None
    assert branch_keeper.project_branch_id == branch.id
    assert branch_keeper.canonical_name == "Branch keeper"
    # Lineage stays on the entity that produced it. Reading the branch keeper
    # follows the merge to the duplicate's edges and attributes them to it.
    with selected_branch_scope(branch.id):
        keeper_upstream = {
            (edge.upstream_id, edge.downstream_id)
            for edge in upstream_of(
                db_session,
                asset_kind=AssetKind.ENTITY,
                asset_id=branch_keeper_id,
                tenant_id=project.tenant_id,
            )
        }
    assert keeper_upstream == {
        (source.id, branch_keeper_id),
        (keeper_source.id, branch_keeper_id),
    }
    stored = db_session.exec(
        select(AssetEdge)
        .where(col(AssetEdge.upstream_id).in_([source.id, keeper_source.id]))
        .execution_options(include_all_project_branches=True)
    ).all()
    assert {(edge.project_branch_id, edge.downstream_id) for edge in stored} == {
        (None, duplicate.id),
        (None, keeper.id),
    }
    branch_keeper = db_session.get(Entity, branch_keeper_id)
    assert branch_keeper is not None
    # The duplicate keeps its protected value; reading the keeper inside the
    # branch shows it through the merge.
    with _as(project, admin_user), selected_branch_scope(branch.id):
        assert (
            render_entity(db_session, branch_keeper)["properties"]["restricted_value"]
            == "Retained evidence"
        )


def test_manual_merge_bulk_returns_conflict_when_revision_compile_fails(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keeper = _entity(db_session, project, "Compile keeper")
    duplicate = _entity(db_session, project, "Compile duplicate")
    db_session.commit()

    def fail_revision(*_args, **_kwargs):
        raise IdentityResolutionError("stale decision evidence")

    monkeypatch.setattr(
        "backend.modules.ontology.resolution.decision_activation.create_entity_graph_revision",
        fail_revision,
    )
    response = admin_client.post(
        "/api/admin/entity-resolution-decisions/manual-merge-bulk",
        json={
            "project_id": str(project.id),
            "keeper_entity_id": str(keeper.id),
            "duplicate_entity_ids": [str(duplicate.id)],
        },
    )

    assert response.status_code == 409, response.text
    assert "could not be compiled" in response.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Entity, duplicate.id) is not None


def test_branch_accept_keeps_a_branch_created_keeper_as_canonical(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    # On a branch, accepting a pair whose keeper was
    # created on that branch must not elect the merged-away Main entity (lower
    # id) as canonical, or every accept fails on the membership foreign key.
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.knowledge.entity_resolution_decisions import (
        RESOLUTION_DECISION_PROPOSED,
    )
    from backend.models.knowledge.identity_resolution import EntityGraphRevisionMembership
    from backend.modules.project_branches.branches import record_branch_change

    retired = Entity(
        id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Main duplicate",
        aliases=["Main duplicate"],
        properties={},
        mention_count=1,
        source_documents=[],
    )
    db_session.add(retired)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="accept-branch",
    )
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        keeper = Entity(
            id=uuid.UUID("ffffffff-ffff-4fff-bfff-ffffffffffff"),
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name="Branch keeper",
            aliases=["Branch keeper"],
            properties={},
            mention_count=1,
            source_documents=[],
        )
        db_session.add(keeper)
        db_session.flush()
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=keeper.id,
            display_name=keeper.canonical_name,
            details={"entity_type": keeper.entity_type},
        )
        decision = EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type_name="person",
            pair_key=":".join(sorted((str(retired.id), str(keeper.id)))),
            source_entity_id=retired.id,
            candidate_entity_id=keeper.id,
            source_entity_snapshot={"id": str(retired.id)},
            candidate_entity_snapshot={"id": str(keeper.id)},
            source_kind="test",
            evidence_label="insufficient_context",
            evidence_value="human review",
            status=RESOLUTION_DECISION_PROPOSED,
        )
        db_session.add(decision)
        db_session.commit()
        decision_id, keeper_id, retired_id = decision.id, keeper.id, retired.id

    response = admin_client.post(
        f"/api/admin/entity-resolution-decisions/{decision_id}/accept",
        headers={
            "X-Tenant-Id": str(project.tenant_id),
            "X-Lodge-Branch-Id": str(branch.id),
        },
        json={"keeper_entity_id": str(keeper_id), "note": "same student"},
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    memberships = db_session.exec(
        select(EntityGraphRevisionMembership)
        .where(EntityGraphRevisionMembership.source_decision_id == decision_id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [(m.canonical_entity_id, m.member_entity_id) for m in memberships] == [
        (keeper_id, retired_id)
    ]
