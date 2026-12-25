"""Tests for the scheduled quality evaluation task."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

import backend.core.ops.tasks.pipelines.quality as quality_task
from backend.core.ops.tasks.pipelines.quality import run_scheduled_quality_eval
from backend.models.documents.documents import Document
from backend.models.operations.quality_runs import QualityRun
from backend.models.projects.projects import Project
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.assets import AssetKind
from backend.modules.quality import create_rule

pytestmark = pytest.mark.unit


def _orphan_rule(session: Session, *, name: str) -> DataQualityRule:
    """Simulate an asset removed after its quality rule was created."""
    rule = DataQualityRule(
        asset_kind=AssetKind.DOCUMENT.value,
        asset_id=uuid.uuid4(),
        name=name,
        rule_type="not_null",
    )
    session.add(rule)
    session.flush()
    return rule


def _doc(
    session: Session,
    project: Project,
    chunks: int = 5,
    tenant_id: uuid.UUID | None = None,
) -> Document:
    d = Document(
        tenant_id=tenant_id,
        project_id=project.id,
        title=f"doc-{uuid.uuid4()}",
        source_path="/x",
        chunk_count=chunks,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


class TestQualityScheduler:
    def test_runs_every_enabled_rule(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project)
        create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="live",
            rule_type="not_null",
        )
        create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="dead",
            rule_type="not_null",
            enabled=False,
        )
        db_session.commit()

        run_scheduled_quality_eval(db_session)

        runs = list(
            db_session.scalars(select(QualityRun).where(QualityRun.asset_id == doc.id)).all()
        )
        names = {r.rule_name for r in runs}
        assert "live" in names
        assert "dead" not in names

    def test_failing_rule_does_not_stop_loop(self, db_session: Session, project: Project) -> None:
        """A broken rule's error outcome doesn't keep the rest from
        running — the scheduler's loop is fail-isolated."""
        good_doc = _doc(db_session, project)
        # Point broken rule at a non-existent asset id so the evaluator
        # emits an error.
        _orphan_rule(db_session, name="broken")
        create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=good_doc.id,
            name="ok",
            rule_type="not_null",
        )
        db_session.commit()

        run_scheduled_quality_eval(db_session)

        runs = {r.rule_name: r.outcome for r in db_session.scalars(select(QualityRun)).all()}
        assert runs.get("broken") == "error"
        assert runs.get("ok") == "pass"

    def test_error_sets_retry_backoff(self, db_session: Session) -> None:
        rule = _orphan_rule(db_session, name="broken")
        db_session.commit()

        run_scheduled_quality_eval(db_session)
        db_session.refresh(rule)

        assert rule.retry_count == 1
        assert rule.next_retry_at is not None
        assert rule.next_scheduled_run_at is not None

    def test_runs_tenant_scoped_rules(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        doc = _doc(db_session, project, tenant_id=tenant_id)
        create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="tenant-live",
            rule_type="not_null",
            tenant_id=tenant_id,
        )
        db_session.commit()

        run_scheduled_quality_eval(db_session)

        run = db_session.scalars(
            select(QualityRun).where(QualityRun.rule_name == "tenant-live")
        ).one()
        assert run.tenant_id == tenant_id
        assert run.outcome == "pass"

    def test_fail_alerts_without_retry(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        doc = _doc(db_session, project, chunks=0)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="empty-doc",
            rule_type="not_null",
        )
        db_session.commit()
        alerts: list[QualityRun] = []
        monkeypatch.setattr(
            quality_task,
            "_dispatch_quality_alert",
            lambda _s, run: alerts.append(run),
        )

        run_scheduled_quality_eval(db_session)

        run = alerts[0]
        assert run.outcome == "fail"
        db_session.refresh(rule)
        assert rule.retry_count == 0
        assert rule.next_retry_at is None
        stored_run = db_session.scalars(
            select(QualityRun).where(QualityRun.rule_name == "empty-doc")
        ).one()
        assert stored_run.outcome == "fail"
