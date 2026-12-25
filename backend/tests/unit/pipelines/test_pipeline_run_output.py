"""Tests for PipelineRunOutput + record_run_output / runs_that_produced."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_run_output, runs_that_produced

pytestmark = pytest.mark.unit


def _seed_run(session: Session, project: Project) -> PipelineRun:
    run = PipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        pipeline_type="ingest",
        status="succeeded",
    )
    session.add(run)
    session.flush()
    return run


def _seed_document(session: Session, project: Project, title: str = "Output") -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"{title.lower().replace(' ', '-')}.txt",
        mime_type="text/plain",
    )
    session.add(document)
    session.flush()
    return document


class TestRecordRunOutput:
    def test_inserts_row_and_stamps_tenant_from_project(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        run = _seed_run(db_session, project)
        document = _seed_document(db_session, project)

        row = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        db_session.flush()

        assert row.pipeline_run_id == run.id
        assert row.tenant_id == project.tenant_id
        assert row.asset_kind == AssetKind.DOCUMENT.value
        assert row.asset_id == document.id
        assert row.materialization_event_id is None

    def test_idempotent(self, db_session: Session, project: Project) -> None:
        run = _seed_run(db_session, project)
        document = _seed_document(db_session, project)

        r1 = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        r2 = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        db_session.flush()

        assert r1.id == r2.id

    def test_event_id_can_be_filled_in_later(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        run = _seed_run(db_session, project)
        document = _seed_document(db_session, project)
        event_id = uuid.uuid4()

        r1 = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        db_session.flush()
        assert r1.materialization_event_id is None

        r2 = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            materialization_event_id=event_id,
        )
        db_session.flush()
        assert r2.id == r1.id
        assert r2.materialization_event_id == event_id

        r3 = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        db_session.flush()
        assert r3.materialization_event_id == event_id

    def test_different_asset_creates_separate_row(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        run = _seed_run(db_session, project)
        first = _seed_document(db_session, project, "First output")
        second = _seed_document(db_session, project, "Second output")

        r1 = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=first.id,
        )
        r2 = record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=second.id,
        )

        assert r1.id != r2.id

    def test_rejects_missing_asset(self, db_session: Session, project: Project) -> None:
        run = _seed_run(db_session, project)

        with pytest.raises(ValueError, match="missing asset"):
            record_run_output(
                db_session,
                pipeline_run_id=run.id,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
            )

    def test_rejects_cross_project_asset(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        run = _seed_run(db_session, project)
        other_project = Project(
            tenant_id=project.tenant_id,
            owner_id=admin_user.id,
            name="Other project",
        )
        db_session.add(other_project)
        db_session.flush()
        other_document = _seed_document(db_session, other_project, "Other output")

        with pytest.raises(ValueError, match="run project"):
            record_run_output(
                db_session,
                pipeline_run_id=run.id,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=other_document.id,
            )

    def test_rejects_tenant_mismatch(self, db_session: Session, project: Project) -> None:
        run = _seed_run(db_session, project)
        document = _seed_document(db_session, project)

        with pytest.raises(ValueError, match="tenant_id does not match project"):
            record_run_output(
                db_session,
                pipeline_run_id=run.id,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=document.id,
                tenant_id=uuid.uuid4(),
            )


class TestRunsThatProduced:
    def test_lists_rows_newest_first(self, db_session: Session, project: Project) -> None:
        document = _seed_document(db_session, project)
        run_a = _seed_run(db_session, project)
        run_b = _seed_run(db_session, project)
        record_run_output(
            db_session,
            pipeline_run_id=run_a.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        record_run_output(
            db_session,
            pipeline_run_id=run_b.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        db_session.flush()

        rows = runs_that_produced(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=project.tenant_id,
        )
        assert len(rows) == 2
        assert {row.pipeline_run_id for row in rows} == {run_a.id, run_b.id}

    def test_empty_when_no_rows(self, db_session: Session, project: Project) -> None:
        rows = runs_that_produced(
            db_session,
            asset_kind=AssetKind.ENTITY,
            asset_id=uuid.uuid4(),
            tenant_id=project.tenant_id,
        )
        assert rows == []

    def test_tenant_isolation(self, db_session: Session, project: Project) -> None:
        document = _seed_document(db_session, project)
        run = _seed_run(db_session, project)
        record_run_output(
            db_session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
        )
        db_session.flush()

        mine = runs_that_produced(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=project.tenant_id,
        )
        other = runs_that_produced(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document.id,
            tenant_id=uuid.uuid4(),
        )
        assert len(mine) == 1
        assert other == []
