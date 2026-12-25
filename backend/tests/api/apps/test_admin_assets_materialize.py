"""Tests for the admin asset-registry endpoints."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.api.apps.admin_assets_helpers import *  # noqa: F403


class TestMaterialize:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.post(
            "/api/admin/assets/network_mapping/materialize",
            json={"partition_key": str(uuid.uuid4())},
        )
        assert res.status_code == 403

    def test_unauth_is_401(self, client: TestClient) -> None:
        res = client.post(
            "/api/admin/assets/network_mapping/materialize",
            json={"partition_key": str(uuid.uuid4())},
        )
        assert res.status_code == 401

    def test_unknown_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/assets/nonexistent.asset/materialize",
            json={},
        )
        assert res.status_code == 404

    def test_partitioned_asset_requires_partition_key(
        self,
        admin_client: TestClient,
    ) -> None:
        """All shipped assets are dynamically partitioned. Posting
        without a partition_key must fail with 400 + an actionable
        message naming the dimension."""
        res = admin_client.post(
            "/api/admin/assets/network_mapping/materialize",
            json={},
        )
        assert res.status_code == 400
        detail = res.json()["detail"]
        assert "network_mappings" in detail

    def test_unregistered_partition_key_is_400(
        self,
        admin_client: TestClient,
    ) -> None:
        """A partition_key not in ``dynamic_partition_keys`` for the
        target dimension is rejected before the asset's compute fn
        ever runs. The tenant-scope validation guard now runs first
        (confining a tenant admin to their own backing rows), so an
        unregistered key is caught there with a not-found 400 rather
        than reaching the dispatcher. Closes the cross-tenant
        smuggling vector where an arbitrary UUID could trigger
        compute against another tenant's row."""
        res = admin_client.post(
            "/api/admin/assets/network_mapping/materialize",
            json={"partition_key": str(uuid.uuid4())},
        )
        assert res.status_code == 400
        detail = res.json()["detail"]
        assert "not registered" in detail

    def test_partition_key_invalid_uuid_blocked_at_existence_guard(
        self,
        admin_client: TestClient,
    ) -> None:
        """Sanity: a literal non-UUID string also fails the
        existence guard before the asset's compute fn parses it."""
        res = admin_client.post(
            "/api/admin/assets/network_mapping/materialize",
            json={"partition_key": "not-a-uuid"},
        )
        assert res.status_code == 400

    def test_happy_path_dispatches_compute_and_records_materialization(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,  # pytest fixture from conftest
    ) -> None:
        """End-to-end: real NetworkMapping + real backing tables →
        endpoint dispatches → compute runs → asset_materializations
        row lands → response reports succeeded=1."""
        import pandas as pd

        from backend.core.tables.ingestion.core import create_table_from_dataframe
        from backend.models.workspaces.network_mappings import NetworkMapping

        # Seed real DataTables through the transaction-backed ingestion path.
        node_table = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="n",
            source_filename="n.csv",
            df=pd.DataFrame({"id": [1, 2]}),
            physical_name_hint=f"data_{uuid.uuid4().hex[:8]}_n",
        )
        edge_table = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="e",
            source_filename="e.csv",
            df=pd.DataFrame({"source": [1], "target": [2]}),
            physical_name_hint=f"data_{uuid.uuid4().hex[:8]}_e",
        )
        db_session.commit()

        mapping = NetworkMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="probe-mapping",
            node_table_id=node_table.id,
            edge_table_id=edge_table.id,
            node_id_col="id",
            edge_source_col="source",
            edge_target_col="target",
        )
        db_session.add(mapping)
        db_session.commit()
        db_session.refresh(mapping)

        # Register the partition key so the existence guard accepts
        # it (the production sensor that does this in scheduled mode
        # hasn't shipped — admin dispatch still requires the key to
        # be in the registry first).
        from backend.modules.asset_graph.assets.network_mapping import (
            NETWORK_MAPPINGS_PARTITION_SPEC,
        )
        from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key

        add_partition_key(db_session, NETWORK_MAPPINGS_PARTITION_SPEC, str(mapping.id))
        db_session.commit()

        res = admin_client.post(
            "/api/admin/assets/network_mapping/materialize",
            json={"partition_key": str(mapping.id)},
        )
        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["asset_key"] == "network_mapping"
        assert body["partition_key"] == str(mapping.id)
        assert body["succeeded"] == 1
        assert body["failed"] == 0
        assert body["skipped"] == 0

        # Materialization stream got a row from the dispatch.
        from sqlmodel import col, select

        events = list(
            db_session.execute(
                select(AssetMaterialization).where(col(AssetMaterialization.asset_id) == mapping.id)
            )
            .scalars()
            .all()
        )
        assert len(events) >= 1

        # Audit row landed for the admin action — every other admin
        # mutation surface in the codebase records to audit_log,
        # this one MUST too. Pin the contract.
        from backend.models.audit.logs import AuditLog

        audits = list(
            db_session.execute(
                select(AuditLog)
                .where(col(AuditLog.event_type) == "admin.asset.materialize")
                .where(col(AuditLog.target_id) == "network_mapping")
            )
            .scalars()
            .all()
        )
        assert len(audits) >= 1
        latest = audits[-1]
        assert latest.target_type == "asset"
        assert latest.outcome == "success"
        details = latest.details or {}
        assert details.get("partition_key") == str(mapping.id)
        assert details.get("succeeded") == 1

    def test_partition_key_max_length_enforced(
        self,
        admin_client: TestClient,
    ) -> None:
        """``partition_key`` is pydantic-validated at 256 chars max
        — defense against an unbounded payload reaching the
        registry / compute fn."""
        res = admin_client.post(
            "/api/admin/assets/network_mapping/materialize",
            json={"partition_key": "x" * 1024},
        )
        assert res.status_code == 422
