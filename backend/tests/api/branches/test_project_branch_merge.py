"""Project branch commit and merge integration tests."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.core.ontology.branch_visibility import is_main_owned, main_owned_clause
from backend.core.security.sql_safety import build_data_table_name
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.provenance_operations import (
    ORIGIN_CONNECTOR_IMPORTED,
    AssetUnitProvenance,
    ProvenanceOperation,
)
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION, EntityEmbedding
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationEvent,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineTrigger,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.read_models.revision_entity_lookup import (
    canonical_endpoint_ids_for_relationship,
)
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.project_branches.branch_checks import branch_checks
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.stage_state import uncommitted_changes
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.integration


def test_merge_promotes_dedup_membership_and_keeps_relationships_readable(
    db_session: Session,
    project: Project,
) -> None:
    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme",
        aliases=[],
        properties={},
        source_locator={"url": "https://example.test/acme"},
    )
    victim = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme Inc.",
        aliases=[],
        properties={},
        source_locator={"url": "https://example.test/acme-inc"},
    )
    prospect = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="prospect",
        canonical_name="Acme prospect",
        aliases=[],
        properties={},
        source_locator={"url": "https://example.test/prospect"},
    )
    db_session.add_all([keeper, victim, prospect])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=prospect.id,
        to_entity_id=victim.id,
        relationship_type="candidate_for",
        properties={},
        source_locator={"url": "https://example.test/evidence"},
    )
    db_session.add(relationship)
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="candidate_for",
            display_name="Candidate for",
            from_entity_type="prospect",
            to_entity_type="organization",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.commit()
    keeper_id, victim_id, relationship_id = keeper.id, victim.id, relationship.id
    prospect_id = prospect.id

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Deduplicate Acme",
    )
    db_session.add(branch)
    db_session.commit()

    with branch_scope(branch.id):
        victim_copy = ensure_branch_entity(db_session, victim)
        victim_copy_id = victim_copy.id
        with system_scope(db_session):
            merge_entity_batch(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                keeper_entity_id=keeper_id,
                duplicate_entity_ids=[victim_copy_id],
                actor_id=None,
                canonical_name=None,
                note="Deduplicate Acme",
            )
        db_session.flush()
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
        for change in changes:
            set_change_staged(
                db_session,
                branch=branch,
                change_id=change.id,
                staged=True,
                actor_id=None,
            )
        commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Deduplicate Acme",
        )
        db_session.commit()
        checks = branch_checks(db_session, branch)
        assert checks["ready"] is True, [
            check for check in checks["checks"] if check["status"] != "passed"
        ]
        run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
        db_session.commit()
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(db_session, run=claimed)
        complete_branch_run(
            db_session,
            run=claimed,
            lease_token=claimed.lease_token,
            report=report,
        )

    # The duplicate stays as a member of the keeper; the promoted merge hides
    # it on Main rather than deleting it, and the edge stays where it was
    # stored while reads follow the membership to the keeper.
    db_session.expire_all()
    promoted_victim = db_session.get(Entity, victim_id)
    promoted_keeper = db_session.get(Entity, keeper_id)
    promoted_relationship = db_session.get(EntityRelationship, relationship_id)
    assert promoted_victim is not None
    assert promoted_keeper is not None
    assert promoted_keeper.archived_at is None
    assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
        victim_id: keeper_id
    }
    assert promoted_relationship is not None
    assert canonical_endpoint_ids_for_relationship(db_session, promoted_relationship) == (
        prospect_id,
        keeper_id,
    )
    assert "Acme Inc." in promoted_keeper.aliases


def test_post_merge_retry_returns_the_recorded_report(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Resume merge cleanup",
        status="merging",
        merged_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    lease_token = uuid.uuid4()
    with branch_scope(branch.id):
        run = ProjectBranchMergeRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            action="merge",
            status="running",
            stage="purging",
            lease_token=lease_token,
            lease_expires_at=utcnow(),
            attempt_count=2,
            report={"commit_id": str(uuid.uuid4()), "retain_source": True},
        )
        db_session.add(run)
        db_session.commit()

    report = execute_branch_run(db_session, run=run)
    assert report == run.report
    complete_branch_run(
        db_session,
        run=run,
        lease_token=lease_token,
        report=report,
    )
    db_session.refresh(branch)
    assert branch.status == "merged"


def test_merge_rebases_committed_operation_away_from_uncommitted_entity_copy(
    db_session: Session,
    project: Project,
) -> None:
    athlete = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name="Remy Delor",
        properties={"ranking": 12},
    )
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"upvote-{uuid.uuid4()}",
        display_name="Upvote athlete",
        target_entity_type="athlete",
    )
    db_session.add_all([athlete, operation_type])
    db_session.commit()
    athlete_id = athlete.id

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ranking operations",
    )
    db_session.add(branch)
    db_session.commit()

    with branch_scope(branch.id):
        working_athlete = ensure_branch_entity(db_session, athlete)
        working_athlete.properties = {"ranking": 13}
        db_session.add(working_athlete)
        operation_run = OntologyOperationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            operation_type_id=operation_type.id,
            target_entity_id=working_athlete.id,
            target_entity_ids=[str(working_athlete.id)],
            status="succeeded",
        )
        db_session.add(operation_run)
        db_session.flush()
        event = OntologyOperationEvent(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            operation_run_id=operation_run.id,
            kind="succeeded",
        )
        db_session.add(event)
        db_session.flush()
        operation_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="ontology_operation",
            resource_id=operation_run.id,
            display_name="Remy Delor upvote",
            details={"status": "succeeded"},
        )
        assert operation_change is not None
        set_change_staged(
            db_session,
            branch=branch,
            change_id=operation_change.id,
            staged=True,
            actor_id=None,
        )
        commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Commit governed vote audit",
        )
        db_session.commit()
        working_athlete_id = working_athlete.id
        operation_run_id = operation_run.id
        event_id = event.id

    # The entity edit stays uncommitted on purpose: the merge leaves it out.
    merge_run = enqueue_branch_run(
        db_session,
        branch=branch,
        action="merge",
        actor_id=None,
        leave_uncommitted=uncommitted_changes(db_session, branch.id)[0],
    )
    claimed = claim_branch_run(db_session, run_id=merge_run.id)
    assert claimed is not None and claimed.lease_token is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(
        db_session,
        run=claimed,
        lease_token=claimed.lease_token,
        report=report,
    )
    db_session.expire_all()

    merged_run = db_session.get(OntologyOperationRun, operation_run_id)
    assert merged_run is not None
    assert merged_run.project_branch_id is None
    assert merged_run.target_entity_id == athlete_id
    assert merged_run.target_entity_ids == [str(athlete_id)]
    merged_event = db_session.get(OntologyOperationEvent, event_id)
    assert merged_event is not None
    assert merged_event.project_branch_id is None
    # The uncommitted entity edit did not merge: it is kept on the merge's
    # residual branch, and Main still has the original.
    retained = db_session.exec(
        select(Entity)
        .where(Entity.id == working_athlete_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert retained.properties == {"ranking": 13}
    assert retained.project_branch_id == uuid.UUID(report["membership"]["residual_branch_id"])
    assert db_session.get(Entity, athlete_id).properties == {"ranking": 12}


def test_graph_copy_on_write_merge_rebases_relationships_and_sidecars(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="team",
            display_name="Team",
            operational_config={
                "enabled": True,
                "initial_state": "active",
                "states": [{"name": "active", "display_name": "Active"}],
            },
        )
    )
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Wisconsin",
        properties={"conference": "Big Ten"},
        source_locator={"url": "https://example.test/wisconsin"},
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Michigan",
        properties={},
        source_locator={"url": "https://example.test/michigan"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="competes_with",
        properties={"sport": "basketball"},
        source_locator={"url": "https://example.test/schedule"},
    )
    db_session.add(relationship)
    db_session.commit()
    source_id = source.id
    target_id = target.id
    relationship_id = relationship.id

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Graph rebase",
    )
    db_session.add(branch)
    db_session.commit()

    with branch_scope(branch.id):
        working_source = ensure_branch_entity(db_session, source)
        working_source.properties = {"conference": "Big Ten", "wins": 25}
        db_session.add(working_source)
        db_session.flush()
        working_relationship = db_session.exec(
            select(EntityRelationship)
            .where(col(EntityRelationship.project_branch_id) == branch.id)
            .where(EntityRelationship.relationship_type == "competes_with")
        ).one()
        db_session.add(
            OntologyObjectState(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_id=working_source.id,
                entity_type="team",
                state="active",
                state_context={"reviewed": True},
            )
        )
        db_session.add(
            EntityProfile(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_id=working_source.id,
                display_name="Wisconsin Badgers",
                source_fingerprint="branch-profile",
            )
        )
        db_session.add(
            EntityEmbedding(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_id=working_source.id,
                entity_type_name="team",
                model_version="branch-test",
                rendered_hash="branch-embedding",
                embedding=[0.0] * EMBEDDING_DIMENSION,
            )
        )
        db_session.flush()
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
        graph_changes = [
            change for change in changes if change.resource_kind in {"entity", "relationship"}
        ]
        assert {change.resource_kind for change in graph_changes} == {
            "entity",
            "relationship",
        }
        for change in graph_changes:
            set_change_staged(
                db_session,
                branch=branch,
                change_id=change.id,
                staged=True,
                actor_id=None,
            )
        commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Update Wisconsin graph facts",
        )
        db_session.commit()
        working_source_id = working_source.id
        working_relationship_id = working_relationship.id

    merge_run = enqueue_branch_run(
        db_session,
        branch=branch,
        action="merge",
        actor_id=None,
    )
    claimed = claim_branch_run(db_session, run_id=merge_run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    db_session.expire_all()

    merged_source = db_session.get(Entity, source_id)
    merged_relationship = db_session.get(EntityRelationship, relationship_id)
    assert merged_source is not None
    assert merged_source.properties == {"conference": "Big Ten", "wins": 25}
    assert merged_relationship is not None
    assert merged_relationship.from_entity_id == source_id
    assert merged_relationship.to_entity_id == target_id
    # The working copies were applied to their Main rows; the copies themselves
    # moved to the merge's residual branch and are not Main.
    residual_id = uuid.UUID(report["membership"]["residual_branch_id"])
    for model, working_id in (
        (Entity, working_source_id),
        (EntityRelationship, working_relationship_id),
    ):
        working = db_session.exec(
            select(model)
            .where(model.id == working_id)
            .execution_options(include_all_project_branches=True)
        ).one()
        assert working.project_branch_id == residual_id
    state = db_session.exec(
        select(OntologyObjectState)
        .where(OntologyObjectState.entity_id == source_id)
        .where(main_owned_clause(OntologyObjectState))
        .execution_options(include_all_project_branches=True)
    ).one()
    profile = db_session.exec(
        select(EntityProfile)
        .where(EntityProfile.entity_id == source_id)
        .where(main_owned_clause(EntityProfile))
        .execution_options(include_all_project_branches=True)
    ).one()
    embedding = db_session.exec(
        select(EntityEmbedding)
        .where(EntityEmbedding.entity_id == source_id)
        .where(main_owned_clause(EntityEmbedding))
        .execution_options(include_all_project_branches=True)
    ).one()
    assert state.state_context == {"reviewed": True}
    assert profile.display_name == "Wisconsin Badgers"
    assert embedding.model_version == "branch-test"
    # Graph edits are audited by their per-change provenance, not by one
    # materialization event per row.
    assert not db_session.exec(
        select(AssetMaterialization)
        .where(col(AssetMaterialization.asset_kind).in_(["entity", "relationship"]))
        .execution_options(include_all_project_branches=True)
    ).all()


def test_workflow_automation_is_one_branch_resource_and_merges_once(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        enqueued.append,
    )
    environment_response = admin_client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "Automation branch"},
    )
    assert environment_response.status_code == 201, environment_response.text
    project_branch_id = uuid.UUID(environment_response.json()["id"])

    definition_response = admin_client.post(
        "/api/admin/pipelines/definitions",
        headers={"X-Lodge-Branch-Id": str(project_branch_id)},
        json={
            "project_id": str(project.id),
            "name": "Canonical branch automation",
            "status": "draft",
            "workspace_kind": "workflow_automation",
            "nodes": [],
            "triggers": [],
        },
    )
    assert definition_response.status_code == 201, definition_response.text
    definition_id = uuid.UUID(definition_response.json()["id"])

    review = admin_client.get(f"/api/admin/pipelines/branches/{project_branch_id}/changes")
    assert review.status_code == 200, review.text
    assert [
        (change["resource_kind"], change["resource_id"]) for change in review.json()["changes"]
    ] == [("workflow_automation", str(definition_id))]

    change_id = review.json()["changes"][0]["id"]
    staged = admin_client.patch(
        f"/api/admin/pipelines/branches/{project_branch_id}/changes/{change_id}",
        json={"staged": True},
    )
    assert staged.status_code == 200, staged.text
    committed = admin_client.post(
        f"/api/admin/pipelines/branches/{project_branch_id}/commits",
        json={"message": "Add canonical automation"},
    )
    assert committed.status_code == 201, committed.text
    started = admin_client.post(
        f"/api/admin/pipelines/branches/{project_branch_id}/merge-runs",
        json={"action": "merge"},
    )
    assert started.status_code == 202, started.text
    run_id = uuid.UUID(started.json()["id"])
    assert enqueued == [str(run_id)]

    run = claim_branch_run(db_session, run_id=run_id)
    assert run is not None
    report = execute_branch_run(db_session, run=run)
    complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)

    definition = db_session.exec(
        select(ManagedPipelineDefinition)
        .where(ManagedPipelineDefinition.id == definition_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert definition.project_branch_id is None
    version = db_session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == definition_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    trigger = db_session.exec(
        select(ManagedPipelineTrigger)
        .where(ManagedPipelineTrigger.definition_id == definition_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert version.project_branch_id is None
    assert trigger.project_branch_id is None
    assert report["promoted"] == {"workflow_automation": 1}


def test_project_branch_stage_commit_and_merge_promotes_only_committed_changes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueued: list[str] = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        enqueued.append,
    )
    environment_response = admin_client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "Rowing enrichment"},
    )
    assert environment_response.status_code == 201, environment_response.text
    project_branch_id = uuid.UUID(environment_response.json()["id"])

    source_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Official roster source",
        pg_table_name=build_data_table_name(project.id, "official_roster_source"),
        columns=[{"name": "name", "type": "text"}],
        row_count=12,
        source_filename="official-roster.html",
    )
    db_session.add(source_table)
    db_session.flush()
    committed_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        display_name="Athlete profiles",
        pg_table_name=build_data_table_name(project.id, "athlete_profiles"),
        columns=[{"name": "name", "type": "text"}],
        row_count=12,
        source_filename="official-roster.html",
    )
    uncommitted_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        display_name="Crawl scratch",
        pg_table_name=build_data_table_name(project.id, "crawl_scratch"),
        columns=[{"name": "url", "type": "text"}],
        row_count=40,
        source_filename="crawl.json",
    )
    with branch_scope(project_branch_id):
        db_session.add(committed_table)
        db_session.add(uncommitted_table)
        db_session.flush()
        accepted_edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=source_table.id,
            downstream_kind="datatable",
            downstream_id=committed_table.id,
            edge_type="produces",
        )
        trial_edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=source_table.id,
            downstream_kind="datatable",
            downstream_id=uncommitted_table.id,
            edge_type="produces",
        )
        source_operation = ProvenanceOperation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            asset_kind="datatable",
            asset_id=committed_table.id,
            operation_type="structured_extract",
            origin_class=ORIGIN_CONNECTOR_IMPORTED,
            source_refs=[{"url": "https://example.test/official-roster"}],
        )
        db_session.add(accepted_edge)
        db_session.add(trial_edge)
        db_session.add(source_operation)
        db_session.flush()
        unit = AssetUnitProvenance(
            tenant_id=project.tenant_id,
            project_id=project.id,
            asset_kind="datatable",
            asset_id=committed_table.id,
            unit_key="row:athlete-1",
            locator={"row": 1},
            origin_class=ORIGIN_CONNECTOR_IMPORTED,
            operation_id=source_operation.id,
            edge_id=accepted_edge.id,
            source_asset_kind="datatable",
            source_asset_id=source_table.id,
        )
        db_session.add(unit)
        db_session.flush()
        committed_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=committed_table.id,
            display_name=committed_table.display_name,
        )
        uncommitted_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=uncommitted_table.id,
            display_name=uncommitted_table.display_name,
        )
    assert committed_change is not None and uncommitted_change is not None
    committed_table_id = committed_table.id
    uncommitted_table_id = uncommitted_table.id
    accepted_edge_id = accepted_edge.id
    trial_edge_id = trial_edge.id
    unit_id = unit.id
    db_session.commit()

    review = admin_client.get(f"/api/admin/pipelines/branches/{project_branch_id}/changes")
    assert review.status_code == 200, review.text
    assert review.json()["ready"] is False
    assert review.json()["committed_count"] is None
    assert review.json()["has_uncommitted"] is True

    staged = admin_client.patch(
        f"/api/admin/pipelines/branches/{project_branch_id}/changes/{committed_change.id}",
        json={"staged": True},
    )
    assert staged.status_code == 200, staged.text
    assert staged.json()["state"] == "staged"
    committed = admin_client.post(
        f"/api/admin/pipelines/branches/{project_branch_id}/commits",
        json={"message": "Add verified athlete profiles"},
    )
    assert committed.status_code == 201, committed.text

    post_commit_write = admin_client.post(
        "/api/admin/pipelines/definitions",
        headers={"X-Lodge-Branch-Id": str(project_branch_id)},
        json={
            "project_id": str(project.id),
            "name": "Uncommitted follow-up trial",
            "status": "draft",
            "workspace_kind": "workflow_automation",
            "nodes": [],
            "triggers": [],
        },
    )
    assert post_commit_write.status_code == 201, post_commit_write.text

    committed_review = admin_client.get(
        f"/api/admin/pipelines/branches/{project_branch_id}/changes"
    )
    assert committed_review.status_code == 200, committed_review.text
    assert committed_review.json()["latest_commit"] is not None
    assert committed_review.json()["has_uncommitted"] is True
    left_out = uncommitted_changes(db_session, uuid.UUID(str(project_branch_id)))[0]
    assert left_out >= 1

    # A merge carries commits only: it names what it would leave out and waits
    # for the operator to choose that, for that exact count.
    refused = admin_client.post(
        f"/api/admin/pipelines/branches/{project_branch_id}/merge-runs",
        json={"action": "merge"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "uncommitted_changes"
    assert refused.json()["detail"]["uncommitted"] == left_out
    assert f"leave_uncommitted={left_out}" in refused.json()["detail"]["message"]
    started = admin_client.post(
        f"/api/admin/pipelines/branches/{project_branch_id}/merge-runs",
        json={"action": "merge", "leave_uncommitted": left_out},
    )
    assert started.status_code == 202, started.text
    run_id = uuid.UUID(started.json()["id"])
    assert enqueued == [str(run_id)]
    persisted_progress = admin_client.get(
        f"/api/admin/pipelines/branches/{project_branch_id}/changes"
    )
    assert persisted_progress.status_code == 200, persisted_progress.text
    assert persisted_progress.json()["latest_run"]["id"] == str(run_id)
    assert persisted_progress.json()["latest_run"]["status"] == "queued"

    run = claim_branch_run(db_session, run_id=run_id)
    assert run is not None
    progress: list[tuple[str, int, int, int]] = []
    # As the worker runs it: the platform's own role, no request principal.
    with branch_worker_scope(db_session):
        report = execute_branch_run(
            db_session,
            run=run,
            publish_progress=lambda stage, completed, total, records: progress.append(
                (stage, completed, total, records)
            ),
        )
        complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)

    environment = db_session.get(ProjectBranch, project_branch_id)
    stored_run = db_session.get(ProjectBranchMergeRun, run_id)
    promoted_table = db_session.exec(
        select(DataTable)
        .where(DataTable.id == committed_table_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    retained_table = db_session.exec(
        select(DataTable)
        .where(DataTable.id == uncommitted_table_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    assert promoted_table.project_branch_id is None
    assert retained_table is not None
    assert retained_table.project_branch_id == project_branch_id
    assert report["left_out"]["changes"] == left_out
    with branch_scope(project_branch_id):
        assert (
            db_session.exec(select(DataTable).where(DataTable.id == uncommitted_table_id)).one().id
            == uncommitted_table_id
        )
    assert (
        db_session.exec(select(DataTable).where(DataTable.id == uncommitted_table_id)).first()
        is None
    )
    stored_edges = list(
        db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.id.in_([accepted_edge_id, trial_edge_id]))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    edge_scopes = {edge.id: edge.project_branch_id for edge in stored_edges}
    # Lineage of the committed table is Main's; lineage of the uncommitted
    # table moved to the merge's residual branch and is not.
    assert is_main_owned(
        next(edge for edge in stored_edges if edge.id == accepted_edge_id), db_session
    )
    assert edge_scopes[trial_edge_id] == uuid.UUID(report["membership"]["residual_branch_id"])
    promoted_unit = db_session.exec(
        select(AssetUnitProvenance)
        .where(AssetUnitProvenance.id == unit_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert is_main_owned(promoted_unit, db_session)
    merge_provenance = db_session.exec(
        select(ProvenanceOperation)
        .where(
            ProvenanceOperation.asset_id == committed_table_id,
            ProvenanceOperation.operation_type == "branch_merge",
            ProvenanceOperation.project_branch_id.is_(None),
        )
        .execution_options(include_all_project_branches=True)
    ).one()
    assert merge_provenance.metadata_json["branch_commit_id"] == committed.json()["id"]
    assert environment is not None and environment.status == "merged"
    assert environment.archived_at is None
    assert db_session.exec(
        select(ProjectBranchChange).where(ProjectBranchChange.branch_id == project_branch_id)
    ).all()
    assert stored_run is not None and stored_run.status == "succeeded"
    stages = [item[0] for item in progress]
    assert "detaching_conversations" not in stages
    assert not any(stage.startswith("purging") for stage in stages)
    assert progress[-1][1] == progress[-1][2]


def test_merge_skips_relationships_already_in_main_and_promotes_the_rest(
    db_session: Session,
    project: Project,
) -> None:
    """The failure that forced a wholesale revert.

    A branch commit held two good tables plus relationships that Main already
    recorded. Because a duplicate fact failed the readiness gate, the merge
    was refused outright, and the only escape was reverting the whole commit
    -- discarding the tables along with the redundancy. Nothing about a
    duplicate needs deciding: it is already applied, so the merge drops it and
    promotes everything else.
    """

    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="org",
        canonical_name="Cascadia Outfitters",
        properties={},
        source_locator={"url": "https://example.test/cascadia"},
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="org",
        canonical_name="Northstar Athletics",
        properties={},
        source_locator={"url": "https://example.test/northstar"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.flush()
    # Main already records the fact.
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="candidacy_for_organization",
            properties={},
            source_locator={"url": "https://example.test/main"},
        )
    )
    db_session.commit()

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Prospecting",
    )
    db_session.add(branch)
    db_session.commit()

    with branch_scope(branch.id):
        duplicate = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="candidacy_for_organization",
            properties={},
            source_locator={"url": "https://example.test/main"},
        )
        table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            display_name="Prospect tracker",
            pg_table_name=build_data_table_name(project.id, "prospect_tracker"),
            columns=[{"name": "org", "type": "text"}],
            row_count=12,
            content_hash="prospect-tracker-hash",
            source_filename="prospects.csv",
        )
        db_session.add(duplicate)
        db_session.add(table)
        db_session.flush()
        for kind, resource, name in (
            ("relationship", duplicate, "candidacy_for_organization"),
            ("datatable", table, "Prospect tracker"),
        ):
            change = record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind=kind,
                resource_id=resource.id,
                display_name=name,
            )
            set_change_staged(
                db_session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        commit_staged_changes(db_session, branch=branch, actor_id=None, message="prospecting work")
        db_session.commit()
        table_id = table.id
        # Captured before the merge: a skipped duplicate is never promoted, so
        # it is purged with the rest of the branch-only state and the ORM
        # instance is gone by the time the report is checked.
        duplicate_id = duplicate.id

    from backend.modules.project_branches.branch_checks import branch_checks

    with branch_scope(branch.id):
        checks = branch_checks(db_session, branch)

    # The duplicate no longer blocks, and it is counted rather than hidden
    # behind five example strings.
    assert checks["ready"] is True
    duplicate_check = next(
        check for check in checks["checks"] if check["name"] == "relationship_live_conflicts"
    )
    assert duplicate_check["status"] == "passed"
    assert duplicate_check["count"] == 1
    assert checks["conflict_summary"]["auto_skippable"] == 1

    run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
    db_session.commit()
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)

    # The table merged; the redundant relationship did not, and the report
    # says so by name rather than dropping it silently.
    assert report["skipped_already_in_main"] == [
        {
            "kind": "relationship",
            "name": "candidacy_for_organization",
            "resource_id": str(duplicate_id),
        }
    ]
    assert report["promoted"].get("datatable") == 1
    assert "relationship" not in report["promoted"]

    promoted_table = db_session.get(DataTable, table_id)
    assert promoted_table is not None
    assert promoted_table.project_branch_id is None
    # Main still holds exactly one copy of the fact.
    assert (
        len(
            db_session.exec(
                select(EntityRelationship).where(
                    EntityRelationship.project_id == project.id,
                    main_owned_clause(EntityRelationship),
                    EntityRelationship.relationship_type == "candidacy_for_organization",
                )
            ).all()
        )
        == 1
    )


def test_merge_completes_its_own_lifecycle_stamp_from_inside_branch_scope(
    db_session: Session,
    project: Project,
    admin_user: "User",
) -> None:
    """The merge's final bookkeeping write must survive the branch write guard.

    A merge runs inside its own branch scope and finishes by stamping
    status/merged_at/merged_by/archived_at on the branch row. When the
    self-write allowlist held only {status, updated_at}, the run promoted every
    committed resource and then raised BranchScopeViolation on that last write,
    rolling the whole merge back at the last step. The branch returned
    to active and the run retried forever.

    Enqueue-only tests could not see this: they assert status == "merging" and
    stop before the run executes.
    """

    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Lifecycle source",
        pg_table_name=build_data_table_name(project.id, "lifecycle_source"),
        columns=[{"name": "value", "type": "text"}],
        row_count=3,
        source_filename="lifecycle.csv",
    )
    db_session.add(table)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Lifecycle",
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)

    actor = admin_user.id
    with branch_scope(branch.id):
        branch_table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            display_name="Lifecycle output",
            pg_table_name=build_data_table_name(project.id, "lifecycle_output"),
            columns=[{"name": "value", "type": "text"}],
            row_count=3,
            source_filename="lifecycle-output.csv",
        )
        db_session.add(branch_table)
        db_session.flush()
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=branch_table.id,
            display_name="Lifecycle output",
        )
        set_change_staged(
            db_session, branch=branch, change_id=change.id, staged=True, actor_id=actor
        )
        commit_staged_changes(db_session, branch=branch, actor_id=actor, message="lifecycle")
        # requested_by is a real actor, exactly as it is for an operator-driven
        # merge: that is what makes merged_by a *changed* column.
        run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=actor)
        db_session.commit()

    # The worker shape: execute then complete on ONE session, with the branch
    # still checked out around both. execute_branch_run pops its promotion
    # exemption on the way out, so the branch row it left dirty is flushed by
    # complete_branch_run's commit with the write guard fully armed.
    with branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(db_session, run=claimed)
        complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)

    assert claimed.status == "succeeded"
    db_session.refresh(branch)
    assert branch.status == "merged"
    assert branch.merged_at is not None
    assert branch.merged_by == actor
    assert branch.archived_at is None


def test_merge_reuses_a_main_lineage_edge_with_no_locator(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A branch edge identical to a Main edge joins it, NULL locators included.

    ``locator = NULL`` never matches, so the twin was missed and promoting the
    branch edge hit ``uq_asset_edge_endpoints_type`` (NULLS NOT DISTINCT).
    """

    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        lambda _run_id: None,
    )
    created = admin_client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "Resync"},
    )
    assert created.status_code == 201, created.text
    branch_id = uuid.UUID(created.json()["id"])

    source = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Feed",
        pg_table_name=build_data_table_name(project.id, "feed"),
        columns=[{"name": "name", "type": "text"}],
        row_count=3,
        source_filename="teams.csv",
    )
    db_session.add(source)
    db_session.flush()
    main_edge_id: uuid.UUID
    with branch_scope(branch_id):
        table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            display_name="Teams",
            pg_table_name=build_data_table_name(project.id, "teams"),
            columns=[{"name": "name", "type": "text"}],
            row_count=3,
            source_filename="teams.csv",
        )
        db_session.add(table)
        db_session.flush()
        branch_edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=source.id,
            downstream_kind="datatable",
            downstream_id=table.id,
            edge_type="produces",
        )
        db_session.add(branch_edge)
        db_session.flush()
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=table.id,
            display_name=table.display_name,
        )
    main_edge = AssetEdge(
        tenant_id=project.tenant_id,
        upstream_kind="datatable",
        upstream_id=source.id,
        downstream_kind="datatable",
        downstream_id=table.id,
        edge_type="produces",
    )
    db_session.add(main_edge)
    db_session.flush()
    assert branch_edge.locator is None and main_edge.project_branch_id is None
    main_edge_id, branch_edge_id, table_id = main_edge.id, branch_edge.id, table.id
    assert change is not None
    db_session.commit()

    staged = admin_client.patch(
        f"/api/admin/pipelines/branches/{branch_id}/changes/{change.id}",
        json={"staged": True},
    )
    assert staged.status_code == 200, staged.text
    committed = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/commits", json={"message": "Teams"}
    )
    assert committed.status_code == 201, committed.text
    started = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge-runs", json={"action": "merge"}
    )
    assert started.status_code == 202, started.text
    run = claim_branch_run(db_session, run_id=uuid.UUID(started.json()["id"]))
    assert run is not None
    report = execute_branch_run(db_session, run=run)
    complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)

    edges = db_session.exec(
        select(AssetEdge)
        .where(AssetEdge.downstream_id == table_id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [edge.id for edge in edges] == [main_edge_id]
    assert branch_edge_id != main_edge_id
    stored_run = db_session.get(ProjectBranchMergeRun, run.id)
    assert stored_run is not None and stored_run.status == "succeeded"


def test_merge_keeps_an_asset_the_branch_archived_archived(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The branch is the record: an asset it archived stays archived on Main."""

    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        lambda _run_id: None,
    )
    created = admin_client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "Cleanup"},
    )
    assert created.status_code == 201, created.text
    branch_id = uuid.UUID(created.json()["id"])
    with branch_scope(branch_id):
        table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            display_name="Source evidence",
            pg_table_name=build_data_table_name(project.id, "source_evidence"),
            columns=[{"name": "name", "type": "text"}],
            row_count=3,
            source_filename="evidence.csv",
            archived_at=utcnow(),
        )
        db_session.add(table)
        db_session.flush()
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=table.id,
            display_name=table.display_name,
        )
    assert change is not None
    table_id = table.id
    db_session.commit()

    staged = admin_client.patch(
        f"/api/admin/pipelines/branches/{branch_id}/changes/{change.id}",
        json={"staged": True},
    )
    assert staged.status_code == 200, staged.text
    committed = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/commits", json={"message": "Archive"}
    )
    assert committed.status_code == 201, committed.text
    started = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge-runs", json={"action": "merge"}
    )
    assert started.status_code == 202, started.text
    run = claim_branch_run(db_session, run_id=uuid.UUID(started.json()["id"]))
    assert run is not None
    report = execute_branch_run(db_session, run=run)
    complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)

    promoted = db_session.exec(
        select(DataTable)
        .where(DataTable.id == table_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert promoted.project_branch_id is None
    assert promoted.archived_at is not None
    stored_run = db_session.get(ProjectBranchMergeRun, run.id)
    assert stored_run is not None and stored_run.status == "succeeded"
