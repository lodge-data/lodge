"""DB-backed upstream freshness tests for the transform scheduler."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.core.transforms.scheduler import _has_fresh_upstream
from backend.models.assets.materializations import AssetMaterialization
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.unit.operations.transform_scheduler_test_helpers import seed_input, seed_transform

pytestmark = pytest.mark.unit


class TestHasFreshUpstream:
    def test_no_inputs_returns_false(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        transform = seed_transform(
            db_session,
            project,
            display_name="no_inputs",
            source_code="SELECT 1",
            inputs=[],
        )
        assert _has_fresh_upstream(db_session, transform, datetime.now(timezone.utc)) is False

    def test_input_materialization_after_last_run_fires(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="hu_fire", rows=[])
        last_run = datetime.now(timezone.utc) - timedelta(hours=1)
        transform = seed_transform(
            db_session,
            project,
            display_name="hu_fire_t",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
            last_run_at=last_run,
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
        assert _has_fresh_upstream(db_session, transform, datetime.now(timezone.utc)) is True

    def test_input_materialization_before_last_run_skipped(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="hu_skip", rows=[])
        last_run = datetime.now(timezone.utc) - timedelta(minutes=5)
        transform = seed_transform(
            db_session,
            project,
            display_name="hu_skip_t",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
            last_run_at=last_run,
        )
        db_session.add(
            AssetMaterialization(
                tenant_id=None,
                asset_kind="datatable",
                asset_id=upstream.id,
                run_id=None,
                emitted_at=datetime.now(timezone.utc) - timedelta(hours=1),
            )
        )
        db_session.commit()
        assert _has_fresh_upstream(db_session, transform, datetime.now(timezone.utc)) is False

    def test_unrecognized_input_kind_skipped(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Unknown input kinds must not be passed to the materialization filter."""
        upstream = seed_input(db_session, project, suffix="hu_unknown", rows=[])
        transform = seed_transform(
            db_session,
            project,
            display_name="hu_unknown_t",
            source_code="SELECT 1",
            inputs=[
                {"kind": "not_a_real_kind", "id": str(uuid.uuid4())},
                {"kind": "datatable", "id": str(upstream.id)},
            ],
        )
        assert _has_fresh_upstream(db_session, transform, datetime.now(timezone.utc)) is False

    def test_first_run_with_any_upstream_event_fires(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="hu_first", rows=[])
        transform = seed_transform(
            db_session,
            project,
            display_name="hu_first_t",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        )
        db_session.add(
            AssetMaterialization(
                tenant_id=None,
                asset_kind="datatable",
                asset_id=upstream.id,
                run_id=None,
                emitted_at=datetime.now(timezone.utc),
            )
        )
        db_session.commit()
        assert _has_fresh_upstream(db_session, transform, datetime.now(timezone.utc)) is True

    def test_document_query_connector_sync_after_last_run_fires(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        connector = ConnectorConfig(
            id=uuid.uuid4(),
            project_id=project.id,
            connector_type="gmail",
            display_name="Gmail",
            credentials_encrypted="test",
            last_sync_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        db_session.add(connector)
        db_session.commit()
        last_run = datetime.now(timezone.utc) - timedelta(hours=1)
        transform = seed_transform(
            db_session,
            project,
            display_name="hu_doc_query_t",
            source_code="SELECT 1",
            inputs=[
                {
                    "kind": "document",
                    "mode": "query",
                    "name": "docs",
                    "where": {"connector_id": str(connector.id)},
                }
            ],
            last_run_at=last_run,
        )

        assert _has_fresh_upstream(db_session, transform, datetime.now(timezone.utc)) is True
