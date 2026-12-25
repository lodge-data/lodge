"""The repair puts misread quota refusals back in service and restores lost reasons."""

import importlib
import json
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

QUOTA_403 = (
    "Connector sync failed: permission_drift -- <HttpError 403 when requesting "
    "https://www.googleapis.com/drive/v3/files?q=trashed+%3D+false returned "
    "\"User rate limit exceeded.\". Details: \"[{'message': 'User rate limit exceeded.', "
    "'domain': 'usageLimits', 'reason': 'userRateLimitExceeded'}]\">"
)
ACCESS_403 = (
    "Connector sync failed: permission_drift -- <HttpError 403 returned "
    '"The user does not have sufficient permissions for this file.". Details: '
    "\"[{'reason': 'insufficientFilePermissions'}]\">"
)


def _connection(connection, *, connector_type, status, kind, error_at=None):
    connector_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO connector_configs (id, connector_type, status, last_error_kind,"
            " last_error_at, consecutive_failures, updated_at)"
            " VALUES (:id, :type, :status, :kind, :at, 1, '2026-10-01T02:27:24Z')"
        ),
        {
            "id": connector_id,
            "type": connector_type,
            "status": status,
            "kind": kind,
            "at": error_at,
        },
    )
    return connector_id


def _sync(connection, connector_id, *, status, message=None, details=None, at):
    connection.execute(
        text(
            "INSERT INTO ingestion_jobs (id, connector_id, job_type, status, error_message,"
            " result_details, created_at, completed_at)"
            " VALUES (:id, :connector, 'connector_sync', :status, :message,"
            " CAST(:details AS jsonb), :at, :at)"
        ),
        {
            "id": uuid.uuid4(),
            "connector": connector_id,
            "status": status,
            "message": message,
            "details": json.dumps(details or {}),
            "at": at,
        },
    )


def _state(connection, connector_id):
    return connection.execute(
        text(
            "SELECT status, last_error_kind,"
            " to_char(last_error_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),"
            " consecutive_failures"
            " FROM connector_configs WHERE id = :id"
        ),
        {"id": connector_id},
    ).one()


def test_repair_reclassifies_quota_refusals_and_restores_missing_reasons(database_url, monkeypatch):
    engine = create_engine(database_url)
    schema = f"connection_error_repair_{uuid.uuid4().hex}"
    migration = importlib.import_module("backend.migrations.versions.0869_connection_error_repair")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE connector_configs (id uuid PRIMARY KEY, connector_type text,"
                    " status text, last_error_kind text, last_error_at timestamptz,"
                    " consecutive_failures int, updated_at timestamptz)"
                )
            )
            connection.execute(
                text(
                    "CREATE TABLE ingestion_jobs (id uuid PRIMARY KEY, connector_id uuid,"
                    " job_type text, status text, error_message text, result_details jsonb,"
                    " created_at timestamptz, completed_at timestamptz)"
                )
            )
            quota = _connection(
                connection, connector_type="google_drive", status="error", kind="permission_drift"
            )
            _sync(connection, quota, status="complete", at="2026-11-11T12:46:00Z")
            _sync(connection, quota, status="failed", message=QUOTA_403, at="2026-11-11T13:01:00Z")
            real_loss = _connection(
                connection, connector_type="google_drive", status="error", kind="permission_drift"
            )
            _sync(
                connection,
                real_loss,
                status="failed",
                message=ACCESS_403,
                at="2026-11-11T13:01:00Z",
            )
            # The newest sync decides: a quota refusal that a real loss followed stays a loss.
            lost_after_quota = _connection(
                connection, connector_type="gmail", status="error", kind="permission_drift"
            )
            _sync(
                connection,
                lost_after_quota,
                status="failed",
                message=QUOTA_403,
                at="2026-11-10T00:00:00Z",
            )
            _sync(
                connection,
                lost_after_quota,
                status="failed",
                message=ACCESS_403,
                at="2026-11-11T00:00:00Z",
            )
            # Only Google reports quota as a 403 with these reasons.
            other_provider = _connection(
                connection, connector_type="azure_blob", status="error", kind="permission_drift"
            )
            _sync(
                connection,
                other_provider,
                status="failed",
                message=QUOTA_403,
                at="2026-11-11T13:01:00Z",
            )
            lost_reason = _connection(
                connection, connector_type="azure_blob", status="error", kind=None
            )
            _sync(
                connection,
                lost_reason,
                status="failed",
                message="permission_drift -- AuthorizationPermissionMismatch",
                details={"error_kind": "permission_drift"},
                at="2026-10-01T02:27:05Z",
            )
            no_record = _connection(connection, connector_type="asana", status="error", kind=None)
            healthy = _connection(connection, connector_type="asana", status="active", kind=None)
            connection.commit()

            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            migration.upgrade()
            connection.commit()

            assert _state(connection, quota)[:2] == ("active", "rate_limited")
            assert _state(connection, quota)[3] == 1
            assert _state(connection, real_loss)[:2] == ("error", "permission_drift")
            assert _state(connection, lost_after_quota)[:2] == ("error", "permission_drift")
            assert _state(connection, other_provider)[:2] == ("error", "permission_drift")
            status, kind, error_at, _ = _state(connection, lost_reason)
            assert (status, kind) == ("error", "permission_drift")
            assert error_at == "2026-10-01 02:27:05"
            status, kind, error_at, _ = _state(connection, no_record)
            assert (status, kind) == ("error", "unknown")
            assert error_at == "2026-10-01 02:27:24"
            assert _state(connection, healthy)[:2] == ("active", None)

            # Running it again changes nothing.
            migration.upgrade()
            connection.commit()
            assert _state(connection, quota)[:2] == ("active", "rate_limited")
            assert _state(connection, no_record)[:2] == ("error", "unknown")
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
