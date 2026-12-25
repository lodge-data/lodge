"""Retention coverage for the ontology history purge task.

Proves the per-table windows, the 0-disables switch, the audit events,
and the three safety guards:

- the newest projection run per (source asset, projector) survives,
- unresolved raw observations survive at any age,
- asset-graph executions for live documents survive while orphans die.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

import backend.core.ops.tasks.retention.ontology_history as history
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_extraction_batches import (
    OntologyExtractionBatch,
    OntologyExtractionBatchDocument,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

NOW = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=120)
FRESH = NOW - timedelta(days=1)


@pytest.fixture
def retention_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(history.settings, "ontology_projection_run_retention_days", 30)
    monkeypatch.setattr(history.settings, "domain_event_retention_days", 90)
    monkeypatch.setattr(history.settings, "ontology_raw_observation_retention_days", 90)
    monkeypatch.setattr(history.settings, "asset_graph_execution_retention_days", 30)
    monkeypatch.setattr(history.settings, "ontology_extraction_batch_retention_days", 90)


def _run(
    project: Project,
    *,
    status: str = "completed",
    started_at: datetime,
    completed_at: datetime | None = None,
    source_asset_id: uuid.UUID,
    projector_id: str = "single_pass_extraction",
) -> OntologyProjectionRun:
    return OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="document",
        source_asset_id=source_asset_id,
        projector_id=projector_id,
        write_scope=f"{projector_id}:scope",
        status=status,
        started_at=started_at,
        completed_at=completed_at,
    )


def _observation(
    project: Project,
    *,
    resolution_status: str,
    updated_at: datetime,
    raw_name: str,
) -> OntologyRawObservation:
    return OntologyRawObservation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation_kind="entity_type",
        raw_name=raw_name,
        normalized_name=raw_name.lower(),
        source_asset_kind="document",
        source_asset_id=uuid.uuid4(),
        resolution_status=resolution_status,
        updated_at=updated_at,
    )


def _execution(
    *,
    asset_key: str = "entities",
    partition_key: str,
    status: str = AssetGraphExecutionStatus.SUCCEEDED,
    updated_at: datetime,
    dead_lettered_at: datetime | None = None,
) -> AssetGraphExecution:
    return AssetGraphExecution(
        asset_key=asset_key,
        partition_key=partition_key,
        dedupe_key=f"test{chr(31)}{asset_key}{chr(31)}{partition_key}{chr(31)}{uuid.uuid4()}",
        status=status,
        created_at=updated_at,
        updated_at=updated_at,
        dead_lettered_at=dead_lettered_at,
    )


def _batch(
    project: Project,
    *,
    status: str,
    completed_at: datetime | None,
    updated_at: datetime,
) -> OntologyExtractionBatch:
    return OntologyExtractionBatch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope_kind="all",
        status=status,
        completed_at=completed_at,
        updated_at=updated_at,
    )


class TestProjectionRunPurge:
    def test_old_terminal_and_stuck_running_purged_fresh_kept(
        self, db_session: Session, project: Project, retention_windows: None
    ) -> None:
        asset = uuid.uuid4()
        old_terminal = _run(
            project, started_at=OLD, completed_at=OLD, source_asset_id=asset
        )
        old_stuck = _run(
            project,
            status="running",
            started_at=OLD + timedelta(hours=1),
            source_asset_id=asset,
        )
        fresh_terminal = _run(
            project, started_at=FRESH, completed_at=FRESH, source_asset_id=asset
        )
        newest = _run(
            project,
            started_at=FRESH + timedelta(hours=1),
            completed_at=FRESH + timedelta(hours=1),
            source_asset_id=asset,
        )
        db_session.add_all([old_terminal, old_stuck, fresh_terminal, newest])
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.projection_runs_purged == 2
        remaining = {
            row.id for row in db_session.exec(select(OntologyProjectionRun)).all()
        }
        assert remaining == {fresh_terminal.id, newest.id}

    def test_guard_newest_run_per_asset_and_projector_survives_any_age(
        self, db_session: Session, project: Project, retention_windows: None
    ) -> None:
        asset = uuid.uuid4()
        older = _run(
            project,
            started_at=OLD - timedelta(days=1),
            completed_at=OLD - timedelta(days=1),
            source_asset_id=asset,
        )
        newest_for_asset = _run(
            project, started_at=OLD, completed_at=OLD, source_asset_id=asset
        )
        other_projector = _run(
            project,
            started_at=OLD - timedelta(days=2),
            completed_at=OLD - timedelta(days=2),
            source_asset_id=asset,
            projector_id="another_projector",
        )
        only_run_other_asset = _run(
            project, started_at=OLD, completed_at=OLD, source_asset_id=uuid.uuid4()
        )
        stuck_newest = _run(
            project,
            status="running",
            started_at=OLD,
            source_asset_id=uuid.uuid4(),
        )
        db_session.add_all(
            [older, newest_for_asset, other_projector, only_run_other_asset, stuck_newest]
        )
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        # Only the non-newest run of the shared (asset, projector) group dies;
        # every group's newest run survives regardless of age or status.
        assert result.projection_runs_purged == 1
        remaining = {
            row.id for row in db_session.exec(select(OntologyProjectionRun)).all()
        }
        assert remaining == {
            newest_for_asset.id,
            other_projector.id,
            only_run_other_asset.id,
            stuck_newest.id,
        }

    def test_zero_window_disables_run_purge(
        self, db_session: Session, project: Project, retention_windows: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(history.settings, "ontology_projection_run_retention_days", 0)
        asset = uuid.uuid4()
        db_session.add_all(
            [
                _run(project, started_at=OLD, completed_at=OLD, source_asset_id=asset),
                _run(project, started_at=FRESH, completed_at=FRESH, source_asset_id=asset),
            ]
        )
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.projection_runs_purged == 0
        assert result.projection_run_cutoff is None
        assert len(db_session.exec(select(OntologyProjectionRun)).all()) == 2


class TestDomainEventPurge:
    def test_old_events_purged_fresh_and_audit_log_kept(
        self, db_session: Session, project: Project, retention_windows: None
    ) -> None:
        old_event = DomainEvent(
            tenant_id=project.tenant_id,
            verb="entity.update",
            project_id=project.id,
            payload={},
            emitted_at=OLD,
        )
        fresh_event = DomainEvent(
            tenant_id=project.tenant_id,
            verb="entity.update",
            project_id=project.id,
            payload={},
            emitted_at=FRESH,
        )
        old_audit_row = AuditLog(
            event_type="test.retention.witness",
            outcome="success",
            created_at=OLD,
            # row_hash is schema-enforced NOT NULL; this witness row is
            # inserted directly (not via record_event) so stamp a dummy.
            row_hash="0" * 64,
        )
        db_session.add_all([old_event, fresh_event, old_audit_row])
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.domain_events_purged == 1
        remaining = [
            row.id
            for row in db_session.exec(
                select(DomainEvent).where(DomainEvent.project_id == project.id)
            ).all()
        ]
        assert remaining == [fresh_event.id]
        witness = db_session.exec(
            select(AuditLog).where(col(AuditLog.event_type) == "test.retention.witness")
        ).all()
        assert len(witness) == 1

    def test_zero_window_disables_event_purge(
        self, db_session: Session, project: Project, retention_windows: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(history.settings, "domain_event_retention_days", 0)
        db_session.add(
            DomainEvent(
                tenant_id=project.tenant_id,
                verb="entity.update",
                project_id=project.id,
                payload={},
                emitted_at=OLD,
            )
        )
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.domain_events_purged == 0
        assert len(
            db_session.exec(
                select(DomainEvent).where(DomainEvent.project_id == project.id)
            ).all()
        ) == 1


class TestRawObservationPurge:
    def test_only_old_resolved_rows_purged(
        self, db_session: Session, project: Project, retention_windows: None
    ) -> None:
        old_resolved = _observation(
            project, resolution_status=RESOLUTION_RESOLVED, updated_at=OLD, raw_name="OldResolved"
        )
        fresh_resolved = _observation(
            project,
            resolution_status=RESOLUTION_RESOLVED,
            updated_at=FRESH,
            raw_name="FreshResolved",
        )
        old_unresolved = _observation(
            project,
            resolution_status=RESOLUTION_UNRESOLVED,
            updated_at=OLD,
            raw_name="OldUnresolvedTriage",
        )
        db_session.add_all([old_resolved, fresh_resolved, old_unresolved])
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.raw_observations_purged == 1
        remaining = {
            row.raw_name for row in db_session.exec(select(OntologyRawObservation)).all()
        }
        # GUARD: the unresolved row survives at any age (triage queue).
        assert remaining == {"FreshResolved", "OldUnresolvedTriage"}

    def test_zero_window_disables_observation_purge(
        self, db_session: Session, project: Project, retention_windows: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            history.settings, "ontology_raw_observation_retention_days", 0
        )
        db_session.add(
            _observation(
                project, resolution_status=RESOLUTION_RESOLVED, updated_at=OLD, raw_name="Old"
            )
        )
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.raw_observations_purged == 0
        assert len(db_session.exec(select(OntologyRawObservation)).all()) == 1


class TestAssetGraphExecutionPurge:
    def test_orphans_die_and_live_document_rows_survive(
        self, db_session: Session, project: Project, retention_windows: None
    ) -> None:
        live_doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="live-doc",
            source_path="/retention/live-doc",
        )
        db_session.add(live_doc)
        db_session.commit()

        succeeded_live = _execution(partition_key=str(live_doc.id), updated_at=OLD)
        orphan_succeeded = _execution(partition_key=str(uuid.uuid4()), updated_at=FRESH)
        orphan_dead_letter_fresh = _execution(
            partition_key=str(uuid.uuid4()),
            status=AssetGraphExecutionStatus.DEAD_LETTER,
            updated_at=FRESH,
            dead_lettered_at=FRESH,
        )
        orphan_dead_letter_old = _execution(
            partition_key=str(uuid.uuid4()),
            status=AssetGraphExecutionStatus.DEAD_LETTER,
            updated_at=OLD,
            dead_lettered_at=OLD,
        )
        non_document_dimension = _execution(
            asset_key="datatable",
            partition_key=str(uuid.uuid4()),
            updated_at=OLD,
        )
        db_session.add_all(
            [
                succeeded_live,
                orphan_succeeded,
                orphan_dead_letter_fresh,
                orphan_dead_letter_old,
                non_document_dimension,
            ]
        )
        db_session.commit()

        fixture_ids = {
            succeeded_live.id,
            orphan_succeeded.id,
            orphan_dead_letter_fresh.id,
            orphan_dead_letter_old.id,
            non_document_dimension.id,
        }
        expected_survivors = {
            succeeded_live.id,
            orphan_dead_letter_fresh.id,
            non_document_dimension.id,
        }

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        # Orphaned succeeded row goes immediately; orphaned dead-letter only
        # once past the window. GUARD: the succeeded row for the live
        # document (the freshness ledger) survives despite its age, and a
        # non-document partition dimension is never treated as an orphan.
        assert result.asset_graph_executions_purged == 2
        remaining = {
            row.id
            for row in db_session.exec(
                select(AssetGraphExecution).where(col(AssetGraphExecution.id).in_(fixture_ids))
            ).all()
        }
        assert remaining == expected_survivors

    def test_zero_window_disables_execution_purge(
        self, db_session: Session, project: Project, retention_windows: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(history.settings, "asset_graph_execution_retention_days", 0)
        execution = _execution(partition_key=str(uuid.uuid4()), updated_at=OLD)
        db_session.add(execution)
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.asset_graph_executions_purged == 0
        assert db_session.get(AssetGraphExecution, execution.id) is not None


class TestExtractionBatchPurge:
    def test_old_terminal_batches_purged_with_children(
        self, db_session: Session, project: Project, retention_windows: None
    ) -> None:
        old_terminal = _batch(project, status="completed", completed_at=OLD, updated_at=OLD)
        fresh_terminal = _batch(
            project, status="completed", completed_at=FRESH, updated_at=FRESH
        )
        old_running = _batch(project, status="running", completed_at=None, updated_at=OLD)
        db_session.add_all([old_terminal, fresh_terminal, old_running])
        db_session.commit()
        db_session.add(
            OntologyExtractionBatchDocument(
                tenant_id=project.tenant_id,
                batch_id=old_terminal.id,
                document_id=uuid.uuid4(),
                status="succeeded",
            )
        )
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.extraction_batches_purged == 1
        remaining = {
            row.id for row in db_session.exec(select(OntologyExtractionBatch)).all()
        }
        assert remaining == {fresh_terminal.id, old_running.id}
        # Child rows follow the batch via the FK cascade.
        assert db_session.exec(select(OntologyExtractionBatchDocument)).all() == []

    def test_zero_window_disables_batch_purge(
        self, db_session: Session, project: Project, retention_windows: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            history.settings, "ontology_extraction_batch_retention_days", 0
        )
        db_session.add(
            _batch(project, status="completed", completed_at=OLD, updated_at=OLD)
        )
        db_session.commit()

        result = history.purge_expired_ontology_history(db_session, now=NOW)
        db_session.commit()

        assert result.extraction_batches_purged == 0
        assert len(db_session.exec(select(OntologyExtractionBatch)).all()) == 1


class TestScheduledTaskAudit:
    def test_success_records_audit_event_with_counts(
        self, db_session: Session, project: Project, retention_windows: None
    ) -> None:
        db_session.add(
            DomainEvent(
                tenant_id=project.tenant_id,
                verb="entity.update",
                project_id=project.id,
                payload={},
                emitted_at=datetime.now(timezone.utc) - timedelta(days=365),
            )
        )
        db_session.commit()

        history.run_scheduled_ontology_history_purge(db_session)

        events = db_session.exec(
            select(AuditLog).where(
                col(AuditLog.event_type) == "retention.ontology_history_purge.scheduled"
            )
        ).all()
        assert len(events) == 1
        assert events[0].outcome == "success"
        assert events[0].details["domain_events_purged"] == 1

    def test_failure_records_audit_event_and_reraises(
        self,
        db_session: Session,
        retention_windows: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def boom(session: Session, **_: object) -> None:
            raise RuntimeError("purge exploded")

        monkeypatch.setattr(history, "purge_expired_ontology_history", boom)

        with pytest.raises(RuntimeError, match="purge exploded"):
            history.run_scheduled_ontology_history_purge(db_session)

        events = db_session.exec(
            select(AuditLog).where(
                col(AuditLog.event_type) == "retention.ontology_history_purge.scheduled"
            )
        ).all()
        assert len(events) == 1
        assert events[0].outcome == "failure"
        assert "purge exploded" in events[0].details["error"]
