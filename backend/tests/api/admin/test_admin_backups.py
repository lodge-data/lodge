from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from backend.core.ops.backup import BackupInfo


def test_admin_can_list_backups(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    created_at = datetime(2026, 1, 1, 4, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        "backend.api.admin_backups.backup_ops.list_backups",
        lambda: [
            BackupInfo(
                filename="lodge-20260101-040000.dump",
                size_bytes=123,
                created_at=created_at,
            )
        ],
    )

    res = admin_client.get("/api/admin/backups")

    assert res.status_code == 200
    assert res.json() == [
        {
            "filename": "lodge-20260101-040000.dump",
            "size_bytes": 123,
            "created_at": created_at.isoformat(),
        }
    ]


def test_admin_backup_list_reports_storage_configuration_failure(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "backend.api.admin_backups.backup_ops.list_backups",
        lambda: (_ for _ in ()).throw(OSError("read-only file system")),
    )

    res = admin_client.get("/api/admin/backups")

    assert res.status_code == 503
    assert "Backup storage is unavailable" in res.json()["detail"]
    assert "LODGE_BACKUP_STORE" in res.json()["detail"]
    assert "read-only file system" not in res.json()["detail"]


def test_admin_can_create_backup(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    created_at = datetime(2026, 1, 1, 4, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        "backend.api.admin_backups.backup_ops.create_backup",
        lambda: BackupInfo(
            filename="lodge-20260101-040000.dump",
            size_bytes=123,
            created_at=created_at,
        ),
    )

    res = admin_client.post("/api/admin/backups")

    assert res.status_code == 202
    body = res.json()
    assert body["status"] == "running"
    assert body["filename"] is None
    assert body["size_bytes"] is None

    run_res = admin_client.get("/api/admin/backups/runs/current")

    assert run_res.status_code == 200
    run = run_res.json()
    assert run["id"] == body["id"]
    assert run["status"] == "success"
    assert run["filename"] == "lodge-20260101-040000.dump"
    assert run["size_bytes"] == 123


def test_admin_backup_create_rejects_concurrent_run(
    admin_client: TestClient,
    db_session,
) -> None:
    from backend.models.operations.backup_runs import STATUS_RUNNING, BackupRun

    db_session.add(BackupRun(status=STATUS_RUNNING))
    db_session.commit()

    res = admin_client.post("/api/admin/backups")

    assert res.status_code == 409
    assert "already running" in res.json()["detail"]


def test_admin_can_download_backup_from_non_local_store(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr("backend.api.admin_backups.backup_ops.settings.backup_store", "s3")
    monkeypatch.setattr(
        "backend.api.admin_backups.backup_ops.open_backup_stream",
        lambda filename: iter([b"PG", b"DMP"]) if filename == "lodge-20260101-030000.dump" else [],
    )

    res = admin_client.get("/api/admin/backups/lodge-20260101-030000.dump/download")

    assert res.status_code == 200
    assert res.content == b"PGDMP"
    assert res.headers["content-type"] == "application/octet-stream"
    assert "lodge-20260101-030000.dump" in res.headers["content-disposition"]


def test_download_from_non_local_store_maps_missing_backup_to_404(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr("backend.api.admin_backups.backup_ops.settings.backup_store", "azure")

    def _missing(filename: str):
        raise FileNotFoundError(f"Backup not found: {filename}")

    monkeypatch.setattr("backend.api.admin_backups.backup_ops.open_backup_stream", _missing)

    res = admin_client.get("/api/admin/backups/lodge-20260101-030000.dump/download")

    assert res.status_code == 404


def test_non_admin_cannot_list_backups(user_client: TestClient) -> None:
    res = user_client.get("/api/admin/backups")

    assert res.status_code == 403
