"""Branch isolation and promotion for project-owned child storage."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.files import create_file_asset
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.health import AssetHealth
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.asset_graph.sensors.concrete.entities import (
    document_vectors_on_branch_merge,
)
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    set_change_staged,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.service import create_project_branch

pytestmark = [pytest.mark.contract, pytest.mark.integration]


def _environment(
    session: Session,
    project: Project,
    name: str,
) -> ProjectBranch:
    environment = create_project_branch(
        session,
        project=project,
        name=name,
        actor_id=project.owner_id,
    )
    session.commit()
    return environment


def test_child_rows_follow_main_plus_current_branch_visibility(
    db_session: Session,
    project: Project,
) -> None:
    first = _environment(db_session, project, "First child branch")
    second = _environment(db_session, project, "Second child branch")
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Shared table",
        pg_table_name=f"child_scope_{uuid.uuid4().hex[:12]}",
        source_filename="shared.csv",
    )
    db_session.add(table)
    db_session.flush()
    main_transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="parquet/main.parquet",
        committed_at=datetime.now(timezone.utc),
        idempotency_key="main",
    )
    db_session.add(main_transaction)
    db_session.commit()

    with selected_branch_scope(first.id):
        first_transaction = DataTableTransaction(
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            transaction_type="append",
            parquet_object_key="parquet/first.parquet",
            committed_at=datetime.now(timezone.utc),
            idempotency_key="main",
        )
        db_session.add(first_transaction)
        db_session.commit()
        assert {row.id for row in db_session.exec(select(DataTableTransaction)).all()} == {
            main_transaction.id,
            first_transaction.id,
        }

    db_session.expire_all()
    assert {row.id for row in db_session.exec(select(DataTableTransaction)).all()} == {
        main_transaction.id
    }
    with selected_branch_scope(second.id):
        assert {row.id for row in db_session.exec(select(DataTableTransaction)).all()} == {
            main_transaction.id
        }


def test_polymorphic_child_uniqueness_is_branch_scoped(
    db_session: Session,
    project: Project,
) -> None:
    environment = _environment(db_session, project, "Health overlay")
    asset_id = uuid.uuid4()
    main_health = AssetHealth(
        tenant_id=project.tenant_id,
        asset_kind="document",
        asset_id=asset_id,
        metric_name="freshness",
        value={"status": "main"},
        computed_at=datetime.now(timezone.utc),
    )
    db_session.add(main_health)
    db_session.commit()

    with selected_branch_scope(environment.id):
        branch_health = AssetHealth(
            tenant_id=project.tenant_id,
            asset_kind="document",
            asset_id=asset_id,
            metric_name="freshness",
            value={"status": "branch"},
            computed_at=datetime.now(timezone.utc),
        )
        db_session.add(branch_health)
        db_session.commit()
        assert {row.id for row in db_session.exec(select(AssetHealth)).all()} == {
            main_health.id,
            branch_health.id,
        }

    db_session.expire_all()
    assert {row.id for row in db_session.exec(select(AssetHealth)).all()} == {main_health.id}


def test_physical_unique_indexes_cannot_cross_branch_namespaces(
    db_session: Session,
) -> None:
    rows = db_session.exec(
        text(
            """
            SELECT tablename, indexname
            FROM pg_indexes
            WHERE indexdef LIKE 'CREATE UNIQUE INDEX%'
              AND tablename IN (
                  SELECT table_name
                  FROM information_schema.columns
                  WHERE column_name = 'project_branch_id'
              )
              AND indexdef NOT LIKE '%project_branch_id%'
              AND indexname NOT LIKE '%_pkey'
            ORDER BY tablename, indexname
            """
        )
    ).all()
    assert set(rows) == {
        # Always unbranched: a login request belongs to the source, not a branch.
        ("connector_login_requests", "uq_connector_login_requests_pending_connector"),
        ("data_tables", "data_tables_pg_table_name_key"),
        ("model_dataset_links", "uq_model_dataset_links_role"),
        ("model_run_metrics", "uq_model_run_metrics_point"),
        ("model_run_telemetry_samples", "uq_model_run_telemetry_provider"),
        ("model_versions", "model_versions_training_run_id_key"),
        ("network_graph_artifact_requests", "uq_network_graph_artifact_request"),
        ("ontology_operation_executions", "uq_ontology_operation_execution_run"),
        # A snapshot keys the physical run ID; branch copies have distinct runs.
        ("ontology_operation_input_snapshots", "uq_ontology_operation_input_snapshot_run"),
        # A revision number keys the physical operation type ID, whose label
        # every one of its revisions carries.
        ("ontology_operation_type_revisions", "uq_ontology_operation_type_revision_number"),
        # The caller's own key names one request; a retry returns that run.
        ("ontology_operation_runs", "ux_ontology_operation_runs_idempotency"),
        ("ontology_property_provenance", "uq_ontology_property_prov_tabular_entity_property"),
        ("tabular_relationship_bundles", "uq_tabular_relationship_bundle_source_row"),
        # Always unbranched: the row is keyed by its file, which carries the branch.
        ("video_storyboards", "uq_video_storyboards_file_source"),
        ("workspace_thumbnails", "uq_workspace_thumbnail_target"),
    }


def test_committed_parent_promotes_only_its_branch_owned_children(
    db_session: Session,
    project: Project,
) -> None:
    environment = _environment(db_session, project, "Document child merge")
    with selected_branch_scope(environment.id):
        document = Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Accepted branch document",
            source_path="branch://accepted.txt",
        )
        db_session.add(document)
        db_session.flush()
        chunk = DocumentChunk(
            tenant_id=project.tenant_id,
            document_id=document.id,
            chunk_index=0,
            content="Complete branch-owned source text.",
            token_count=5,
        )
        db_session.add(chunk)
        db_session.commit()
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == environment.id,
                ProjectBranchChange.resource_kind == "document",
                ProjectBranchChange.resource_id == document.id,
            )
        ).one()
        assert db_session.get(DocumentChunk, chunk.id) is not None
        document_id = document.id
        chunk_id = chunk.id
        change_id = change.id
        actor_id = project.owner_id

    db_session.expire_all()
    assert db_session.get(Document, document_id) is None
    assert db_session.get(DocumentChunk, chunk_id) is None

    set_change_staged(
        db_session,
        branch=environment,
        change_id=change_id,
        staged=True,
        actor_id=actor_id,
    )
    commit_staged_changes(
        db_session,
        branch=environment,
        actor_id=actor_id,
        message="Commit accepted document and chunks",
    )
    run = enqueue_branch_run(
        db_session,
        branch=environment,
        action="merge",
        actor_id=actor_id,
    )
    db_session.commit()
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)

    db_session.expire_all()
    merged_document = db_session.get(Document, document_id)
    merged_chunk = db_session.get(DocumentChunk, chunk_id)
    assert merged_document is not None
    assert merged_document.project_branch_id is None
    assert merged_chunk is not None
    assert merged_chunk.project_branch_id is None
    merge_event = db_session.exec(
        select(DomainEvent).where(
            DomainEvent.verb == "asset.branch_merged",
            DomainEvent.asset_kind == "document",
            DomainEvent.asset_id == document_id,
        )
    ).one()
    assert merge_event.project_branch_id is None
    requests = document_vectors_on_branch_merge(event=merge_event, session=db_session)
    assert len(requests) == 1
    assert requests[0].asset_key == "document.vectors"
    assert requests[0].partition_key == str(document_id)


def test_blob_bytes_follow_the_staged_file_reference_through_merge(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    environment = _environment(db_session, project, "Blob reference merge")
    payload = b"branch-private complete evidence"
    with selected_branch_scope(environment.id):
        file_asset = create_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=project.owner_id,
            data=payload,
            filename="evidence.txt",
            content_type="text/plain",
        )
        db_session.commit()
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == environment.id,
                ProjectBranchChange.resource_kind == "file",
                ProjectBranchChange.resource_id == file_asset.id,
            )
        ).one()
        file_id = file_asset.id
        change_id = change.id
        actor_id = project.owner_id

    content_url = f"/api/projects/{project.id}/files/{file_id}/content"
    assert admin_client.get(content_url).status_code == 404
    branch_content = admin_client.get(
        content_url,
        headers={"X-Lodge-Branch-Id": str(environment.id)},
    )
    assert branch_content.status_code == 200
    assert branch_content.content == payload

    set_change_staged(
        db_session,
        branch=environment,
        change_id=change_id,
        staged=True,
        actor_id=actor_id,
    )
    commit_staged_changes(
        db_session,
        branch=environment,
        actor_id=actor_id,
        message="Commit complete evidence blob",
    )
    run = enqueue_branch_run(
        db_session,
        branch=environment,
        action="merge",
        actor_id=actor_id,
    )
    db_session.commit()
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)

    main_content = admin_client.get(content_url)
    assert main_content.status_code == 200
    assert main_content.content == payload


def test_project_delete_is_rejected_before_external_cleanup_on_a_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    environment = _environment(db_session, project, "Reject project purge")

    response = admin_client.delete(
        f"/api/projects/{project.id}",
        headers={"X-Lodge-Branch-Id": str(environment.id)},
    )

    assert response.status_code == 409
    assert "Main-only external mutation" in response.text
    assert db_session.get(Project, project.id) is not None
