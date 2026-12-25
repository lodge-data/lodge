"""Tests for asset-graph execution queue summaries."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.api.apps.admin_assets_helpers import *  # noqa: F403


class TestAssetGraphExecutionSummary:
    def test_execution_listing_includes_queue_scale_summary(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        now = datetime.now(timezone.utc)
        db_session.add_all(
            [
                AssetGraphExecution(
                    asset_key="entities",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fentities\x1f{uuid.uuid4()}",
                    source="sensor_ontology_border",
                    status=AssetGraphExecutionStatus.QUEUED,
                    attempts=0,
                    max_attempts=3,
                    next_attempt_at=now - timedelta(minutes=5),
                ),
                AssetGraphExecution(
                    asset_key="entities",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fentities\x1f{uuid.uuid4()}",
                    source="sensor_ontology_border",
                    status=AssetGraphExecutionStatus.QUEUED,
                    attempts=0,
                    max_attempts=3,
                    next_attempt_at=now + timedelta(minutes=5),
                ),
                AssetGraphExecution(
                    asset_key="tabular_ontology",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1ftabular_ontology\x1f{uuid.uuid4()}",
                    source="pipeline_border",
                    status=AssetGraphExecutionStatus.RUNNING,
                    attempts=1,
                    max_attempts=3,
                    last_started_at=now - timedelta(minutes=2),
                    next_attempt_at=now,
                ),
                AssetGraphExecution(
                    asset_key="network_mapping",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fnetwork_mapping\x1f{uuid.uuid4()}",
                    source="sensor",
                    status=AssetGraphExecutionStatus.SUCCEEDED,
                    attempts=1,
                    max_attempts=3,
                    next_attempt_at=now,
                ),
            ]
        )
        db_session.commit()

        res = admin_client.get("/api/admin/assets/executions?queue=false&limit=2")

        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["total"] == 2
        assert body["truncated"] is True
        summary = body["summary"]
        assert summary["matching_total"] == 4
        assert summary["status_counts"][AssetGraphExecutionStatus.QUEUED] == 2
        assert summary["status_counts"][AssetGraphExecutionStatus.RUNNING] == 1
        assert summary["status_counts"][AssetGraphExecutionStatus.SUCCEEDED] == 1
        assert summary["due_count"] == 1
        assert summary["retryable_count"] == 2
        assert summary["cancellable_count"] == 3
        assert summary["oldest_due_at"] is not None
        assert summary["oldest_running_started_at"] is not None
        assert summary["newest_updated_at"] is not None
        assert summary["groups_truncated"] is False
        groups = {
            (row["asset_key"], row["source"], row["status"]): row["count"]
            for row in summary["groups"]
        }
        assert groups[("entities", "sensor_ontology_border", AssetGraphExecutionStatus.QUEUED)] == 2
        assert groups[("tabular_ontology", "pipeline_border", "running")] == 1

    def test_execution_queue_summary_respects_queue_filter(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        now = datetime.now(timezone.utc)
        db_session.add_all(
            [
                AssetGraphExecution(
                    asset_key="entities",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fentities\x1f{uuid.uuid4()}",
                    source="sensor_ontology_border",
                    status=AssetGraphExecutionStatus.QUEUED,
                    next_attempt_at=now,
                ),
                AssetGraphExecution(
                    asset_key="entities",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fentities\x1f{uuid.uuid4()}",
                    source="sensor_ontology_border",
                    status=AssetGraphExecutionStatus.SUCCEEDED,
                    next_attempt_at=now,
                ),
            ]
        )
        db_session.commit()

        res = admin_client.get("/api/admin/assets/executions")

        assert res.status_code == 200, res.json()
        summary = res.json()["summary"]
        assert summary["matching_total"] == 1
        assert summary["status_counts"] == {AssetGraphExecutionStatus.QUEUED: 1}

    def test_running_execution_is_visible_and_cancellable_in_queue(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        execution = AssetGraphExecution(
            asset_key="network_graph_projection",
            partition_key=str(uuid.uuid4()),
            dedupe_key=f"queue-running-{uuid.uuid4()}",
            status=AssetGraphExecutionStatus.RUNNING,
            attempts=1,
            last_started_at=datetime.now(timezone.utc),
        )
        db_session.add(execution)
        db_session.commit()

        response = admin_client.get("/api/admin/assets/executions?queue=true&limit=10")
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["rows"]) == 1
        assert body["rows"][0]["id"] == str(execution.id)
        assert body["rows"][0]["status"] == "running"
        assert body["rows"][0]["cancellable"] is True
        assert body["rows"][0]["retryable"] is False
        assert body["summary"]["status_counts"] == {"running": 1}
        assert body["summary"]["cancellable_count"] == 1
        assert body["summary"]["oldest_running_started_at"] is not None
