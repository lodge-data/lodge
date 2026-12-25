"""Dispatch tick integration tests for the transform scheduler."""

from __future__ import annotations

import textwrap
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.transforms.scheduler import dispatch_due_transforms
from backend.models.assets.materializations import AssetMaterialization
from backend.models.projects.projects import Project
from backend.tests.unit.operations.transform_scheduler_test_helpers import seed_input, seed_transform

pytestmark = pytest.mark.unit


class TestDispatchDue:
    def test_cron_due_dispatches_and_stamps_last_run(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="dd_cron", rows=[{"id": 1, "label": "x"}])
        transform = seed_transform(
            db_session,
            project,
            display_name="dd_cron_t",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
            schedule_cron="*/5 * * * *",
        )

        result = dispatch_due_transforms(db_session)
        db_session.commit()

        assert result.cron_due == 1
        assert result.dispatched == 1
        assert result.failed == 0
        db_session.refresh(transform)
        assert transform.last_run_at is not None
        assert transform.output_asset_id is not None

    def test_cron_within_window_skipped(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="dd_ww", rows=[])
        last = datetime(2026, 4, 26, 12, 0, 0, tzinfo=timezone.utc)
        now = datetime(2026, 4, 26, 12, 2, 0, tzinfo=timezone.utc)
        transform = seed_transform(
            db_session,
            project,
            display_name="dd_ww_t",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
            schedule_cron="*/5 * * * *",
            last_run_at=last,
        )
        result = dispatch_due_transforms(db_session, now=now)
        db_session.commit()
        assert result.cron_due == 0
        assert result.dispatched == 0
        db_session.refresh(transform)
        assert transform.last_run_at is not None
        assert transform.last_run_at.astimezone(timezone.utc) == last

    def test_upstream_materialization_triggers_dispatch(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="dd_up", rows=[{"id": 1, "label": "x"}])
        last = datetime.now(timezone.utc) - timedelta(hours=1)
        transform = seed_transform(
            db_session,
            project,
            display_name="dd_up_t",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
            auto_rerun_on_upstream=True,
            last_run_at=last,
        )
        db_session.add(
            AssetMaterialization(
                tenant_id=None,
                asset_kind="datatable",
                asset_id=upstream.id,
                run_id=None,
                emitted_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            )
        )
        db_session.commit()

        result = dispatch_due_transforms(db_session)
        db_session.commit()
        assert result.upstream_due == 1
        assert result.dispatched == 1
        db_session.refresh(transform)
        assert transform.last_run_at is not None and transform.last_run_at > last

    def test_cron_and_upstream_both_due_runs_once_counts_both(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="dd_both", rows=[{"id": 1, "label": "x"}])
        last = datetime.now(timezone.utc) - timedelta(minutes=10)
        transform = seed_transform(
            db_session,
            project,
            display_name="dd_both_t",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
            schedule_cron="*/5 * * * *",
            auto_rerun_on_upstream=True,
            last_run_at=last,
        )
        db_session.add(
            AssetMaterialization(
                tenant_id=None,
                asset_kind="datatable",
                asset_id=upstream.id,
                run_id=None,
                emitted_at=datetime.now(timezone.utc) - timedelta(minutes=2),
            )
        )
        db_session.commit()
        result = dispatch_due_transforms(db_session)
        db_session.commit()
        assert result.cron_due == 1
        assert result.upstream_due == 1
        assert result.dispatched == 1
        events = list(
            db_session.scalars(
                select(AssetMaterialization).where(
                    col(AssetMaterialization.asset_id) == transform.output_asset_id
                )
            )
        )
        assert len(events) == 1

    def test_no_triggers_no_scan(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="dd_off", rows=[])
        seed_transform(
            db_session,
            project,
            display_name="dd_off_t",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        )
        result = dispatch_due_transforms(db_session)
        assert result.scanned == 0
        assert result.dispatched == 0

    def test_failing_transform_does_not_block_others(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        bad = seed_transform(
            db_session,
            project,
            display_name="dd_bad",
            source_code='SELECT * FROM "data_abcdef01_does_not_exist"',
            inputs=[],
            schedule_cron="*/5 * * * *",
        )
        good = seed_transform(
            db_session,
            project,
            display_name="dd_good",
            source_code="SELECT 1 AS n",
            inputs=[],
            schedule_cron="*/5 * * * *",
        )
        result = dispatch_due_transforms(db_session)
        db_session.commit()
        assert result.cron_due == 2
        assert result.dispatched == 1
        assert result.failed == 1
        db_session.refresh(good)
        db_session.refresh(bad)
        assert good.last_run_at is not None
        assert bad.last_run_at is None

    def test_python_transform_dispatches(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        source = textwrap.dedent(
            """
            import pandas as pd
            def transform(inputs):
                return pd.DataFrame({"n": [1, 2, 3]})
            """
        )
        transform = seed_transform(
            db_session,
            project,
            display_name="dd_py",
            kind="python",
            source_code=source,
            inputs=[],
            schedule_cron="*/5 * * * *",
        )
        result = dispatch_due_transforms(db_session)
        db_session.commit()
        assert result.dispatched == 1
        db_session.refresh(transform)
        assert transform.last_run_at is not None
        assert transform.output_asset_id is not None

    def test_archived_transform_skipped(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        from backend.models.base import utcnow

        transform = seed_transform(
            db_session,
            project,
            display_name="dd_arc",
            source_code="SELECT 1",
            inputs=[],
            schedule_cron="*/5 * * * *",
            archived_at=utcnow(),
        )
        result = dispatch_due_transforms(db_session)
        assert result.scanned == 0
        db_session.refresh(transform)
        assert transform.last_run_at is None
