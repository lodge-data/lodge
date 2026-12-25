from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.assets.edges import AssetEdge
from backend.models.assets.provenance_operations import (
    ORIGIN_CONNECTOR_IMPORTED,
    AssetUnitProvenance,
    ProvenanceOperation,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommitEntry,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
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
from backend.workers.project_branches import STAGE_COLUMN_LENGTH


def test_branch_merge_progress_can_update_run_from_separate_session(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Progress-safe merge",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(environment)
    db_session.flush()
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=environment.id,
        display_name="Validated profiles",
        pg_table_name=f"test_profiles_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "name", "type": "text"}],
        row_count=1,
        source_filename="profiles.csv",
    )
    with project_branch_scope(environment.id):
        db_session.add(table)
        db_session.flush()
    with project_branch_scope(environment.id):
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="datatable",
            resource_id=table.id,
            display_name=table.display_name,
        )
    assert change is not None
    set_change_staged(
        db_session,
        branch=environment,
        change_id=change.id,
        staged=True,
        actor_id=None,
    )
    commit_staged_changes(
        db_session,
        branch=environment,
        actor_id=None,
        message="Commit validated profiles",
    )
    run = enqueue_branch_run(
        db_session,
        branch=environment,
        action="merge",
        actor_id=None,
    )
    assert run.report["retain_source"] is True
    db_session.commit()

    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None

    progress_records: list[int] = []

    def publish_progress(stage: str, completed: int, total: int, records: int) -> None:
        progress_records.append(records)
        with Session(db_session.get_bind()) as progress_session:
            progress_session.exec(text("SET LOCAL lock_timeout = '1s'"))
            progress_run = progress_session.get(ProjectBranchMergeRun, run.id)
            assert progress_run is not None
            progress_run.stage = stage[:STAGE_COLUMN_LENGTH]
            progress_run.progress = {"completed": completed, "total": total}
            progress_session.add(progress_run)
            progress_session.commit()

    report = execute_branch_run(
        db_session,
        run=claimed,
        publish_progress=publish_progress,
    )

    assert report["checks"]["ready"] is True
    assert progress_records == sorted(progress_records)
    assert progress_records[0] == 1
    assert progress_records[-1] > progress_records[0]
    assert report["promoted"] == {"datatable": 1}
    # The member's rows are Main's until compaction: nothing is purged at merge.
    assert "purge" not in report
    assert report["retain_source"] is True
    db_session.expire_all()
    assert claimed.report == report
    assert environment.merged_at is not None
    assert environment.archived_at is None
    assert db_session.exec(
        select(ProjectBranchChange).where(ProjectBranchChange.branch_id == environment.id)
    ).all()
    monkeypatch.setattr(
        "backend.modules.project_branches.merge.branch_checks_with_conflicts",
        lambda *_args, **_kwargs: pytest.fail("durable promotion attempted readiness again"),
    )
    assert execute_branch_run(db_session, run=claimed) == report


def test_branch_change_details_are_json_safe(
    db_session: Session,
    project: Project,
) -> None:
    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="JSON-safe branch ledger",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(environment)
    db_session.flush()
    entity_id = uuid.uuid4()
    observed_at = datetime.now(timezone.utc)

    with project_branch_scope(environment.id):
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=entity_id,
            display_name="Approval target",
            details={
                "entity_id": entity_id,
                "observed_at": observed_at,
                "nested": [{"target_id": uuid.uuid4()}],
            },
        )

    assert change is not None
    assert change.details["entity_id"] == str(entity_id)
    assert change.details["observed_at"] == observed_at.isoformat()
    assert isinstance(change.details["nested"][0]["target_id"], str)


def test_stable_id_updated_graph_merge_joins_main_without_per_change_promotion(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Bulk graph merge",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    source = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster source",
        pg_table_name=f"test_roster_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "name", "type": "text"}],
        row_count=1,
        source_filename="roster.csv",
    )
    db_session.add(branch)
    db_session.add(source)
    db_session.flush()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="athlete",
        canonical_name="Ada Rower",
        properties={"team": "A"},
        source_asset_kind="datatable",
        source_asset_id=source.id,
    )
    with project_branch_scope(branch.id):
        db_session.add(entity)
        db_session.flush()
        edge = AssetEdge(
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            upstream_kind="datatable",
            upstream_id=source.id,
            downstream_kind="entity",
            downstream_id=entity.id,
            edge_type="produces",
        )
        operation = ProvenanceOperation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            asset_kind="entity",
            asset_id=entity.id,
            operation_type="tabular_materialization",
            origin_class=ORIGIN_CONNECTOR_IMPORTED,
            emitter_kind="system",
        )
        value = OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            target_kind="entity",
            entity_id=entity.id,
            property_name="team",
            value_type="string",
            raw_text="A",
            value_text="A",
        )
        db_session.add(edge)
        db_session.add(operation)
        db_session.add(value)
        db_session.flush()
        unit = AssetUnitProvenance(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            asset_kind="entity",
            asset_id=entity.id,
            unit_key="property:team",
            locator={"property": "team"},
            origin_class=ORIGIN_CONNECTOR_IMPORTED,
            operation_id=operation.id,
            edge_id=edge.id,
        )
        db_session.add(unit)
        # Created on the branch but never committed: its facts must not reach Main.
        draft = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="athlete",
            canonical_name="Draft Rower",
        )
        db_session.add(draft)
        db_session.flush()
        draft_value = OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            target_kind="entity",
            entity_id=draft.id,
            property_name="team",
            value_type="string",
            raw_text="B",
            value_text="B",
        )
        db_session.add(draft_value)
        db_session.flush()
        draft_value_id = draft_value.id
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=entity.id,
            display_name=entity.canonical_name,
        )
    assert change is not None
    # A later materialization updates a row that was originally created on
    # this branch. It is still branch-owned and has no Main predecessor, so
    # the stable-id bulk path must not fall back to one promotion per row.
    change.change_type = "updated"
    db_session.add(change)
    db_session.flush()
    set_change_staged(
        db_session,
        branch=branch,
        change_id=change.id,
        staged=True,
        actor_id=None,
    )
    commit = commit_staged_changes(
        db_session,
        branch=branch,
        actor_id=None,
        message="Commit graph",
    )
    checks = branch_checks(db_session, branch)
    # Only the uncommitted draft stands between the commit and Main, and the
    # merge leaves it out because it is asked to.
    failed_checks = [check["name"] for check in checks["checks"] if check["status"] != "passed"]
    assert failed_checks == ["all_changes_committed"], failed_checks
    run = enqueue_branch_run(
        db_session, branch=branch, action="merge", actor_id=None, leave_uncommitted=1
    )
    db_session.commit()

    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None and claimed.lease_token is not None
    monkeypatch.setattr(
        "backend.modules.project_branches.merge_layered_flip.promote_change",
        lambda *_args, **_kwargs: pytest.fail("stable-id graph row used scalar promotion"),
    )
    progress: list[tuple[str, int, int, int]] = []
    report = execute_branch_run(
        db_session,
        run=claimed,
        publish_progress=lambda stage, completed, total, records: progress.append(
            (stage, completed, total, records)
        ),
    )
    complete_branch_run(
        db_session,
        run=claimed,
        lease_token=claimed.lease_token,
        report=report,
    )

    # Merge by membership: the branch's rows keep their label and are Main's.
    for row in (entity, edge, operation, unit, value):
        db_session.refresh(row)
        assert is_main_owned(row, db_session), row
    db_session.refresh(value)
    assert value.project_branch_id == branch.id
    residual_id = uuid.UUID(report["membership"]["residual_branch_id"])
    # The ambient filters hide the evicted row from every scope; read it raw.
    assert (
        db_session.exec(
            text("SELECT project_branch_id FROM ontology_property_values WHERE id = :id"),
            params={"id": draft_value_id},
        ).scalar_one()
        == residual_id
    )
    assert report["promoted"] == {"entity": 1}
    assert [records for *_rest, records in progress] == sorted(
        records for *_rest, records in progress
    )
    assert db_session.exec(
        select(ProjectBranchCommitEntry).where(
            ProjectBranchCommitEntry.commit_id == commit.id,
            col(ProjectBranchCommitEntry.resource_id) == entity.id,
        )
    ).one()
    assert db_session.exec(
        select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
    ).all()


def test_failed_merge_persists_complete_check_report(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Failed checks remain inspectable",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(branch)
    db_session.flush()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="athlete",
        canonical_name="Missing evidence",
    )
    with project_branch_scope(branch.id):
        db_session.add(entity)
        db_session.flush()
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=entity.id,
            display_name=entity.canonical_name,
        )
    assert change is not None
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
        message="Commit invalid entity",
    )
    db_session.execute(
        text(
            "UPDATE entities SET source_asset_id=NULL, source_mapping_id=NULL, "
            "source_locator=NULL, source_documents=ARRAY[]::varchar[] WHERE id=:entity_id"
        ),
        {"entity_id": entity.id},
    )
    run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
    db_session.commit()
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None

    with pytest.raises(ValueError, match="entity_provenance"):
        execute_branch_run(db_session, run=claimed)
    db_session.rollback()

    persisted = db_session.get(ProjectBranchMergeRun, run.id)
    assert persisted is not None
    checks = persisted.report["checks"]
    assert checks["ready"] is False
    assert (
        next(item for item in checks["checks"] if item["name"] == "entity_provenance")["status"]
        == "failed"
    )
