"""Integration test for the DR readiness endpoint.

Hits ``/api/admin/dr/readiness`` against the real test Postgres so the
``pg_settings`` / ``pg_stat_archiver`` queries are exercised end-to-end.
Host-native development databases may be configured with or without WAL
archiving, so the assertions verify that the endpoint reports the real
cluster posture consistently instead of assuming one fixed setting.

Also asserts the audit-log side effect — the readiness endpoint must
record ``dr.readiness.probe`` so an operator can see the probe in
the incident timeline.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog

pytestmark = pytest.mark.integration


class TestDrReadinessEndpoint:
    def test_admin_can_probe(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/dr/readiness")
        assert res.status_code == 200, res.text
        body = res.json()

        assert isinstance(body["ready"], bool)
        assert isinstance(body["checked_at"], str)
        assert isinstance(body["gates"], list)
        names = {g["name"] for g in body["gates"]}
        assert {
            "wal_level",
            "archive_mode",
            "archive_command",
            "max_wal_senders",
            "pg_stat_archiver",
            "archive_destination",
            "archive_retention",
        }.issubset(names), names

    def test_ready_reflects_failed_gates(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/dr/readiness")
        body = res.json()
        archive_gate = next(g for g in body["gates"] if g["name"] == "archive_mode")
        assert archive_gate["status"] in ("ok", "failed")
        assert body["ready"] is all(g["status"] != "failed" for g in body["gates"])

    def test_each_gate_has_required_fields(self, admin_client: TestClient) -> None:
        body = admin_client.get("/api/admin/dr/readiness").json()
        for g in body["gates"]:
            assert g["name"]
            assert g["status"] in ("ok", "warning", "failed")
            assert isinstance(g["message"], str) and g["message"]

    def test_archive_destination_reflects_env(self, admin_client: TestClient) -> None:
        with (
            patch.dict(os.environ, {"WALG_S3_PREFIX": "s3://test-bucket/wal"}, clear=False),
            patch("backend.core.ops.pitr.evaluate_archive_retention") as retention_probe,
        ):
            retention_probe.return_value = type(
                "Probe",
                (),
                {
                    "status": "warning",
                    "value": "not configured",
                    "message": "missing lifecycle",
                },
            )()
            body = admin_client.get("/api/admin/dr/readiness").json()
        gate = next(g for g in body["gates"] if g["name"] == "archive_destination")
        assert gate["status"] == "ok"
        assert gate["value"] == "walg:s3"
        assert body["archive_destination"] == "walg:s3"

    def test_unauthenticated_is_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/dr/readiness")
        assert res.status_code in (401, 403)

    def test_non_admin_is_rejected(self, user_client: TestClient) -> None:
        # The readiness response leaks cluster config — ordinary
        # users must not see it.
        res = user_client.get("/api/admin/dr/readiness")
        assert res.status_code == 403

    def test_audit_event_recorded(self, admin_client: TestClient, db_session: Session) -> None:
        baseline = len(
            db_session.scalars(
                select(AuditLog).where(AuditLog.event_type == "dr.readiness.probe")
            ).all()
        )

        admin_client.get("/api/admin/dr/readiness")

        db_session.expire_all()
        after = db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == "dr.readiness.probe")
        ).all()
        assert len(after) == baseline + 1
        evt = after[-1]
        # The probe operation itself always succeeds; the *finding* is
        # conveyed via details.ready + details.failed_gates so a
        # post-incident review can reconstruct cluster posture at
        # probe time without conflating "we couldn't run the probe"
        # with "the probe ran and reported a problem".
        assert evt.target_type == "dr_readiness"
        assert evt.details and "failed_gates" in evt.details
        assert evt.details["ready"] is all(
            gate not in evt.details["failed_gates"]
            for gate in (
                "wal_level",
                "archive_mode",
                "archive_command",
                "max_wal_senders",
                "pg_stat_archiver",
                "archive_destination",
                "archive_retention",
            )
        )
