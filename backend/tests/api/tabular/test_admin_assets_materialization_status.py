"""Tests for the admin asset-registry endpoints."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.api.apps.admin_assets_helpers import *  # noqa: F403


def _register_document_partitions(db_session: Session, project: Project, count: int) -> None:
    for _ in range(count):
        document = Document(
            title="partitioned document",
            source_path=f"/test/{uuid.uuid4()}",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        db_session.add(document)
        db_session.flush()
        add_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(document.id))
    db_session.commit()


class TestPartitions:
    def test_unknown_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/assets/nonexistent.asset/partitions")
        assert res.status_code == 404

    def test_dynamic_asset_returns_keys(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """When the dimension has registered partition keys, the
        endpoint returns them sorted with the truncated flag false."""
        _register_document_partitions(db_session, project, 2)

        res = admin_client.get("/api/admin/assets/document.chunks/partitions")
        assert res.status_code == 200
        body = res.json()
        assert body["asset_key"] == "document.chunks"
        assert body["dimension"] == "documents"
        assert body["partition_kind"] == "dynamic"
        assert len(body["keys"]) >= 2
        assert body["total_count"] >= 2
        assert body["truncated"] is False

    def test_partitions_limit_caps_payload_with_truncated_flag(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Server-side limit caps the response payload at the SQL
        layer so a fanout dimension with millions of keys can't
        materialize into a single response. The truncated flag
        tells the UI when to render "showing N of M"."""
        _register_document_partitions(db_session, project, 5)

        res = admin_client.get(
            "/api/admin/assets/document.chunks/partitions?limit=2",
        )
        assert res.status_code == 200
        body = res.json()
        assert len(body["keys"]) == 2
        assert body["total_count"] >= 5
        assert body["truncated"] is True

    def test_partitions_404_sanitizes_attacker_supplied_key(
        self,
        admin_client: TestClient,
    ) -> None:
        """A malicious asset_key with control chars must NOT round-
        trip into the 404 detail. The detail surfaces in admin UI /
        audit log channels; ANSI escapes / newlines could otherwise
        inject styled text or fake log entries."""
        # %1B is ESC, %0A is newline. encodeURIComponent applies on
        # the wire; FastAPI URL-decodes before passing to the handler.
        malicious = "evil%1B%5B31mRED%1B%5B0m%0AFAKE_LOG"
        res = admin_client.get(f"/api/admin/assets/{malicious}/partitions")
        assert res.status_code == 404
        detail = res.json()["detail"]
        assert "\x1b" not in detail
        assert "\n" not in detail


# ---------------------------------------------------------------------
# /admin/assets/{key}/materializations
# ---------------------------------------------------------------------


class TestMaterializations:
    def test_unknown_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/assets/nonexistent.asset/materializations")
        assert res.status_code == 404

    def test_unmapped_asset_returns_empty(self, admin_client: TestClient) -> None:
        """Assets that don't yet write to the materialization stream
        return an empty list rather than a 404 — they're registered
        and the UI shouldn't error, just show "no events yet"."""
        res = admin_client.get("/api/admin/assets/document.chunks/materializations")
        assert res.status_code == 200
        body = res.json()
        assert body["asset_key"] == "document.chunks"
        assert body["rows"] == []

    def test_network_mapping_returns_recent_events(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        """The network_mapping asset writes to the
        materialization stream; this endpoint surfaces the events."""
        # Seed an event directly — the asset itself has end-to-end
        # tests; this is just verifying the read path.
        asset_id = uuid.uuid4()
        event = AssetMaterialization(
            asset_kind=AssetKind.NETWORK_MAPPING.value,
            asset_id=asset_id,
            metadata_json={"node_count": 42, "edge_count": 99},
        )
        db_session.add(event)
        db_session.commit()

        res = admin_client.get("/api/admin/assets/network_mapping/materializations")
        assert res.status_code == 200
        body = res.json()
        assert body["asset_key"] == "network_mapping"
        assert len(body["rows"]) >= 1
        row = body["rows"][0]
        assert row["asset_kind"] == AssetKind.NETWORK_MAPPING.value
        assert row["metadata_json"]["node_count"] == 42

    def test_limit_param_clamps(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        """``limit`` is a query param with a 1..500 range — out-of-band
        values are rejected at the FastAPI layer."""
        for bad in ("0", "501", "-1", "abc"):
            res = admin_client.get(
                f"/api/admin/assets/network_mapping/materializations?limit={bad}",
            )
            assert res.status_code == 422


class TestLineageKindDriftGuard:
    def test_every_mapped_key_is_a_registered_asset(self) -> None:
        """Pin the ``_KEY_TO_LINEAGE_KIND`` mapping: every key in the
        dict MUST correspond to a real registered @asset. If a future
        rename of the asset key (e.g. ``"network_mapping"`` →
        ``"network.mapping"``) misses this site, the materializations
        endpoint silently returns empty results — a regression that
        only surfaces in production.

        This test fails loudly at CI time when the two sites drift."""
        from backend.api.admin_assets.router import _KEY_TO_LINEAGE_KIND
        from backend.modules.asset_graph import all_assets

        registered_keys = {defn.key for defn in all_assets()}
        missing = set(_KEY_TO_LINEAGE_KIND.keys()) - registered_keys
        assert missing == set(), (
            f"_KEY_TO_LINEAGE_KIND references unregistered assets: {missing}. "
            "Either rename the mapping entry to match the registered key, or "
            "remove the entry if the asset was deleted."
        )


class TestStaleMaterializationDiagnostics:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/assets/stale-materializations")
        assert res.status_code == 403

    def test_lists_downstream_assets_with_fresher_upstream(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = Document(
            title="fresh upstream",
            source_path="fresh.txt",
            project_id=project.id,
        )
        downstream = Document(
            title="stale downstream",
            source_path="stale.txt",
            project_id=project.id,
        )
        db_session.add_all([upstream, downstream])
        db_session.flush()
        edge = AssetEdge(
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=downstream.id,
            edge_type="derived_from",
        )
        now = datetime.now(timezone.utc)
        db_session.add_all(
            [
                edge,
                AssetMaterialization(
                    asset_kind=AssetKind.DOCUMENT.value,
                    asset_id=downstream.id,
                    emitted_at=now - timedelta(hours=2),
                ),
                AssetMaterialization(
                    asset_kind=AssetKind.DOCUMENT.value,
                    asset_id=upstream.id,
                    emitted_at=now,
                ),
            ]
        )
        db_session.commit()

        res = admin_client.get("/api/admin/assets/stale-materializations")

        assert res.status_code == 200, res.json()
        rows = res.json()["rows"]
        row = next(item for item in rows if item["asset_id"] == str(downstream.id))
        assert row["asset_kind"] == AssetKind.DOCUMENT.value
        assert row["asset_name"] == "stale downstream"
        assert row["upstream_name"] == "fresh upstream"
        assert row["repair_asset_key"] is None
        assert row["repair_partition_key"] is None

    def test_network_graph_projection_uses_project_partition_for_repair(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = Document(
            title="fresh authorship evidence",
            source_path="fresh.txt",
            project_id=project.id,
        )
        projection = NetworkGraphProjection(
            project_id=project.id,
            tenant_id=project.tenant_id,
            graph_signature="old-signature",
            layout_algorithm="force",
        )
        db_session.add_all([upstream, projection])
        db_session.flush()
        now = datetime.now(timezone.utc)
        db_session.add_all(
            [
                AssetEdge(
                    upstream_kind=AssetKind.DOCUMENT.value,
                    upstream_id=upstream.id,
                    downstream_kind=AssetKind.NETWORK_GRAPH_PROJECTION.value,
                    downstream_id=projection.id,
                    edge_type="authorship_changed",
                ),
                AssetMaterialization(
                    asset_kind=AssetKind.NETWORK_GRAPH_PROJECTION.value,
                    asset_id=projection.id,
                    emitted_at=now - timedelta(hours=2),
                ),
                AssetMaterialization(
                    asset_kind=AssetKind.DOCUMENT.value,
                    asset_id=upstream.id,
                    emitted_at=now,
                ),
            ]
        )
        db_session.commit()

        res = admin_client.get("/api/admin/assets/stale-materializations")

        assert res.status_code == 200, res.json()
        rows = res.json()["rows"]
        row = next(item for item in rows if item["asset_id"] == str(projection.id))
        assert row["asset_kind"] == AssetKind.NETWORK_GRAPH_PROJECTION.value
        assert row["repair_asset_key"] == "network_graph_projection"
        assert row["repair_partition_key"] == str(project.id)

    def test_repair_rejects_unregistered_asset_kind(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = Document(title="not repairable", source_path="doc.txt", project_id=project.id)
        db_session.add(doc)
        db_session.commit()
        db_session.refresh(doc)

        res = admin_client.post(
            f"/api/admin/assets/stale-materializations/repair?asset_kind=document&asset_id={doc.id}",
            json={},
        )

        assert res.status_code == 400
        assert res.json()["detail"] == "no repair action is registered for asset kind 'document'"


class TestAssetGraphExecutions:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/assets/executions")
        assert res.status_code == 403

    def test_queue_lists_failed_and_dead_lettered_executions(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        db_session.add_all(
            [
                AssetGraphExecution(
                    asset_key="network_mapping",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fnetwork_mapping\x1f{uuid.uuid4()}",
                    source="sensor",
                    status=AssetGraphExecutionStatus.DEAD_LETTER,
                    attempts=3,
                    max_attempts=3,
                    dead_lettered_at=datetime.now(timezone.utc),
                    last_error="boom",
                    next_attempt_at=datetime.now(timezone.utc),
                ),
                AssetGraphExecution(
                    asset_key="network_mapping",
                    partition_key=str(uuid.uuid4()),
                    dedupe_key=f"legacy\x1fnetwork_mapping\x1f{uuid.uuid4()}",
                    source="sensor",
                    status=AssetGraphExecutionStatus.SUCCEEDED,
                    attempts=1,
                    max_attempts=3,
                    next_attempt_at=datetime.now(timezone.utc),
                ),
            ]
        )
        db_session.commit()

        res = admin_client.get("/api/admin/assets/executions")

        assert res.status_code == 200, res.json()
        rows = res.json()["rows"]
        assert len(rows) == 1
        assert rows[0]["status"] == AssetGraphExecutionStatus.DEAD_LETTER
        assert rows[0]["dead_lettered_at"] is not None
        assert rows[0]["retryable"] is True

    def test_retry_queues_failed_execution_and_audits(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        row = AssetGraphExecution(
            asset_key="retry.asset",
            partition_key=None,
            dedupe_key="legacy\x1fretry.asset\x1f",
            source="sensor",
            status=AssetGraphExecutionStatus.DEAD_LETTER,
            attempts=3,
            max_attempts=3,
            dead_lettered_at=datetime.now(timezone.utc),
            last_error="boom",
            next_attempt_at=datetime.now(timezone.utc),
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        enqueued: list[dict[str, object]] = []
        monkeypatch.setattr(
            "backend.workers.asset_graph.enqueue_asset_graph_drain",
            lambda **kwargs: enqueued.append(kwargs),
        )

        res = admin_client.post(f"/api/admin/assets/executions/{row.id}/retry")

        assert res.status_code == 200, res.json()
        assert res.json()["asset_key"] == "retry.asset"
        assert res.json()["partition_key"] is None
        assert res.json()["succeeded"] == 0
        assert res.json()["per_asset"] == [
            {"key": "retry.asset", "status": "queued", "error": None, "duration_ms": 0}
        ]
        db_session.refresh(row)
        assert row.source == "sensor"
        assert row.status == AssetGraphExecutionStatus.QUEUED
        assert row.attempts == 3
        assert row.last_error is None
        # One drain, sent after the retry commits, scoped to the row's (main) branch.
        assert enqueued == [{}]

        audits = list(
            db_session.exec(
                select(AuditLog)
                .where(col(AuditLog.event_type) == "admin.asset.execution.retry")
                .where(col(AuditLog.target_id) == str(row.id))
            ).all()
        )
        assert audits

    def test_cancel_queued_execution_marks_terminal_and_audits(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        row = AssetGraphExecution(
            asset_key="entities",
            partition_key=str(uuid.uuid4()),
            dedupe_key=f"legacy\x1fentities\x1f{uuid.uuid4()}",
            source="sensor_ontology_border",
            status=AssetGraphExecutionStatus.QUEUED,
            attempts=0,
            max_attempts=3,
            next_attempt_at=datetime.now(timezone.utc),
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        res = admin_client.post(f"/api/admin/assets/executions/{row.id}/cancel")

        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["status"] == AssetGraphExecutionStatus.CANCELLED
        assert body["retryable"] is True
        db_session.refresh(row)
        assert row.status == AssetGraphExecutionStatus.CANCELLED
        assert row.dead_lettered_at is None
        assert row.last_error == "cancelled by admin"

        listing = admin_client.get("/api/admin/assets/executions")
        assert listing.status_code == 200, listing.json()
        assert any(
            item["id"] == str(row.id)
            and item["status"] == AssetGraphExecutionStatus.CANCELLED
            for item in listing.json()["rows"]
        )

        audits = list(
            db_session.exec(
                select(AuditLog)
                .where(col(AuditLog.event_type) == "admin.asset.execution.cancel")
                .where(col(AuditLog.target_id) == str(row.id))
            ).all()
        )
        assert audits

    def test_retry_queues_cancelled_execution(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        row = AssetGraphExecution(
            asset_key="retry.cancelled.asset",
            partition_key=None,
            dedupe_key="legacy\x1fretry.cancelled.asset\x1f",
            source="manual_ontology_dashboard",
            status=AssetGraphExecutionStatus.CANCELLED,
            attempts=1,
            max_attempts=3,
            last_error="cancelled by admin",
            next_attempt_at=datetime.now(timezone.utc),
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        enqueued: list[dict[str, object]] = []
        monkeypatch.setattr(
            "backend.workers.asset_graph.enqueue_asset_graph_drain",
            lambda **kwargs: enqueued.append(kwargs),
        )

        res = admin_client.post(f"/api/admin/assets/executions/{row.id}/retry")

        assert res.status_code == 200, res.json()
        db_session.refresh(row)
        assert row.status == AssetGraphExecutionStatus.QUEUED
        assert row.attempts == 1
        assert row.last_error is None
        # One drain, sent after the retry commits, scoped to the row's (main) branch.
        assert enqueued == [{}]


# ---------------------------------------------------------------------
# /admin/assets/{key}/backfill
# ---------------------------------------------------------------------
