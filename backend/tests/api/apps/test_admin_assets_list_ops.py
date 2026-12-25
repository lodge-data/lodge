"""Tests for the admin asset-registry endpoints."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.api.apps.admin_assets_helpers import *  # noqa: F403


class TestList:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/assets")
        assert res.status_code == 403

    def test_unauth_is_401(self, client: TestClient) -> None:
        res = client.get("/api/admin/assets")
        assert res.status_code == 401

    def test_admin_lists_registered_assets(self, admin_client: TestClient) -> None:
        """The 6 concrete registered assets should all be present,
        with the documented metadata shape."""
        res = admin_client.get("/api/admin/assets")
        assert res.status_code == 200
        body = res.json()
        keys = {a["key"] for a in body["assets"]}
        # All six registered assets must be visible.
        assert {
            "document.chunks",
            "document.vectors",
            "entities",
            "datatable",
            "schema_snapshot",
            "network_mapping",
        }.issubset(keys)

        # Spot-check shape on one asset.
        chunks = next(a for a in body["assets"] if a["key"] == "document.chunks")
        assert chunks["group"] == "ingestion"
        assert chunks["partitions"]["kind"] == "dynamic"
        assert chunks["partitions"]["name"] == "documents"
        assert chunks["policy"]["asset_key"] == "document.chunks"
        assert chunks["policy"]["enabled"] is True
        assert "effective_freshness_sla_minutes" in chunks["policy"]
        assert chunks["policy"]["effective_downstream_policy"] == "immediate"
        assert isinstance(chunks["deps"], list)

    def test_dependency_edges_visible(self, admin_client: TestClient) -> None:
        """document.vectors and entities both depend on document.chunks;
        the registry list response surfaces those edges."""
        res = admin_client.get("/api/admin/assets")
        assert res.status_code == 200
        rows = {a["key"]: a for a in res.json()["assets"]}
        assert "document.chunks" in rows["document.vectors"]["deps"]
        assert "datatable" in rows["schema_snapshot"]["deps"]


class TestOpsDashboard:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/assets/ops-dashboard")
        assert res.status_code == 403

    def test_admin_gets_lag_failures_backfill_and_stale_counts(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = Document(
            title="ops upstream",
            source_path="ops-upstream.txt",
            project_id=project.id,
        )
        downstream = Document(
            title="ops downstream",
            source_path="ops-downstream.txt",
            project_id=project.id,
        )
        db_session.add_all([upstream, downstream])
        db_session.flush()
        add_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(downstream.id))
        now = datetime.now(timezone.utc)
        db_session.add_all(
            [
                AssetEdge(
                    upstream_kind=AssetKind.DOCUMENT.value,
                    upstream_id=upstream.id,
                    downstream_kind=AssetKind.DOCUMENT.value,
                    downstream_id=downstream.id,
                    edge_type="derived_from",
                ),
                AssetMaterialization(
                    asset_kind=AssetKind.DOCUMENT.value,
                    asset_id=upstream.id,
                    emitted_at=now,
                ),
                AssetMaterialization(
                    asset_kind=AssetKind.DOCUMENT.value,
                    asset_id=downstream.id,
                    emitted_at=now - timedelta(hours=1),
                ),
                AssetGraphExecution(
                    asset_key="network_mapping",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fnetwork_mapping\x1f{uuid.uuid4()}",
                    source="sensor",
                    status=AssetGraphExecutionStatus.QUEUED,
                    attempts=1,
                    max_attempts=3,
                    next_attempt_at=now,
                ),
                AssetGraphExecution(
                    asset_key="network_mapping",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fnetwork_mapping\x1f{uuid.uuid4()}",
                    source="sensor",
                    status=AssetGraphExecutionStatus.DEAD_LETTER,
                    attempts=3,
                    max_attempts=3,
                    dead_lettered_at=now,
                    next_attempt_at=now,
                ),
            ]
        )
        db_session.commit()

        res = admin_client.get("/api/admin/assets/ops-dashboard")

        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["asset_count"] >= 6
        assert body["dependency_edge_count"] >= 1
        assert body["backfill_capable_asset_count"] >= 1
        assert body["dynamic_partition_key_count"] >= 1
        assert body["latest_materialized_at"] is not None
        assert body["materialization_lag_seconds"] is not None
        assert body["stale_node_count"] >= 1
        assert body["queued_execution_count"] >= 1
        assert body["dead_letter_execution_count"] >= 1


# ---------------------------------------------------------------------
# /admin/assets/{key}/policy
# ---------------------------------------------------------------------
