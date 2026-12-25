"""Tests for the per-source error taxonomy.

Each Source must map its SDK's exception types to the unified
`ConnectorErrorKind` enum. The dispatch helper delegates through
`source.categorize_error(exc)` when a source has been constructed,
falling back to its own generic branch otherwise. These tests lock
down both paths.

`categorize_error` is a staticmethod on every concrete source so
tests call it directly on the class without instantiating — no
mock SDK clients required.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.connectors.jobs.dispatch import categorize_connector_error
from backend.core.connectors.sources.errors import (
    MAX_RETRY_AFTER_SECONDS,
    ConnectorErrorKind,
    classify_common_errors,
    redact_secrets,
)
from backend.core.connectors.sources.google_drive import GoogleDriveSource
from backend.core.connectors.sources.onedrive import OneDriveSource
from backend.core.connectors.sources.postgres import (
    PostgresConfigError,
    PostgresSchemaError,
    PostgresSource,
)

pytestmark = pytest.mark.unit


class TestCommonRuntimeErrors:
    def test_missing_ca_bundle_is_runtime_environment_terminal(self):
        exc = OSError(
            "Could not find a suitable TLS CA certificate bundle, "
            "invalid path: /tmp/missing/cacert.pem"
        )

        error = classify_common_errors(exc)

        assert error is not None
        assert error.kind == ConnectorErrorKind.RUNTIME_ENVIRONMENT.value
        assert error.is_terminal is True

    def test_file_not_found_is_runtime_environment_terminal(self):
        error = classify_common_errors(FileNotFoundError(2, "No such file", "/tmp/input"))

        assert error is not None
        assert error.kind == ConnectorErrorKind.RUNTIME_ENVIRONMENT.value
        assert error.is_terminal is True

    def test_disk_full_is_resource_exhausted_terminal(self):
        error = classify_common_errors(OSError(28, "No space left on device"))

        assert error is not None
        assert error.kind == ConnectorErrorKind.RESOURCE_EXHAUSTED.value
        assert error.is_terminal is True

    def test_wrapped_postgres_disk_full_is_resource_exhausted(self):
        driver_error = RuntimeError("could not extend file")
        driver_error.pgcode = "53100"  # type: ignore[attr-defined]
        wrapper = RuntimeError("database write failed")
        wrapper.__cause__ = driver_error

        error = classify_common_errors(wrapper)

        assert error is not None
        assert error.kind == ConnectorErrorKind.RESOURCE_EXHAUSTED.value


# ---------------------------------------------------------------------
# Drive
# ---------------------------------------------------------------------


class TestGoogleDriveCategorizeError:
    def test_refresh_error_is_auth_revoked_terminal(self):
        from google.auth.exceptions import RefreshError

        source = GoogleDriveSource
        error = source.categorize_error(RefreshError("invalid_grant"))
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True

    def test_invalid_token_is_credentials_corrupted_terminal(self):
        from cryptography.fernet import InvalidToken

        source = GoogleDriveSource
        error = source.categorize_error(InvalidToken())
        assert error.kind == ConnectorErrorKind.CREDENTIALS_CORRUPTED.value
        assert error.is_terminal is True

    def test_http_401_is_auth_revoked(self):
        source = GoogleDriveSource
        exc = _make_drive_http_error(status=401)
        error = source.categorize_error(exc)
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True

    def test_http_403_is_permission_drift(self):
        source = GoogleDriveSource
        exc = _make_drive_http_error(status=403)
        error = source.categorize_error(exc)
        assert error.kind == ConnectorErrorKind.PERMISSION_DRIFT.value
        assert error.is_terminal is True

    @pytest.mark.parametrize(
        "reason", ["userRateLimitExceeded", "rateLimitExceeded", "quotaExceeded"]
    )
    def test_http_403_quota_is_rate_limited_not_terminal(self, reason: str):
        body = {
            "error": {
                "code": 403,
                "message": "User rate limit exceeded.",
                "errors": [{"reason": reason, "domain": "usageLimits"}],
            }
        }
        error = GoogleDriveSource.categorize_error(
            _make_drive_http_error(status=403, headers={"Retry-After": "30"}, body=body)
        )
        assert error.kind == ConnectorErrorKind.RATE_LIMITED.value
        assert error.is_terminal is False
        assert error.retry_after == 30.0

    def test_http_403_without_quota_reason_stays_permission_drift(self):
        body = {
            "error": {
                "code": 403,
                "message": "Insufficient permissions",
                "errors": [{"reason": "insufficientFilePermissions"}],
            }
        }
        error = GoogleDriveSource.categorize_error(_make_drive_http_error(status=403, body=body))
        assert error.kind == ConnectorErrorKind.PERMISSION_DRIFT.value
        assert error.is_terminal is True

    def test_http_404_is_folder_not_found(self):
        source = GoogleDriveSource
        error = source.categorize_error(_make_drive_http_error(status=404))
        assert error.kind == ConnectorErrorKind.FOLDER_NOT_FOUND.value
        assert error.is_terminal is True

    def test_http_429_is_rate_limited_with_retry_after(self):
        source = GoogleDriveSource
        error = source.categorize_error(
            _make_drive_http_error(status=429, headers={"Retry-After": "120"})
        )
        assert error.kind == ConnectorErrorKind.RATE_LIMITED.value
        assert error.is_terminal is False
        assert error.retry_after == 120.0

    def test_http_500_is_upstream_5xx(self):
        source = GoogleDriveSource
        error = source.categorize_error(_make_drive_http_error(status=500))
        assert error.kind == ConnectorErrorKind.UPSTREAM_5XX.value
        assert error.is_terminal is False

    def test_connection_error_is_network(self):
        source = GoogleDriveSource
        error = source.categorize_error(ConnectionError("ECONNREFUSED"))
        assert error.kind == ConnectorErrorKind.NETWORK.value
        assert error.is_terminal is False

    def test_unknown_exception_is_unknown(self):
        source = GoogleDriveSource
        error = source.categorize_error(ValueError("???"))
        assert error.kind == ConnectorErrorKind.UNKNOWN.value
        assert error.is_terminal is False


def _make_drive_http_error(
    status: int, headers: dict[str, str] | None = None, body: dict[str, Any] | None = None
) -> Any:
    """Build a googleapiclient HttpError with a scripted status code and JSON body."""
    import json

    from googleapiclient.errors import HttpError

    class _Resp:
        def __init__(self, status: int, headers: dict[str, str] | None) -> None:
            self.status = status
            self.headers = headers or {}
            self.reason = "scripted"

    content = json.dumps(body or {}).encode()
    return HttpError(_Resp(status, headers), content, uri="https://drive.example/api")


# ---------------------------------------------------------------------
# OneDrive
# ---------------------------------------------------------------------


class TestOneDriveCategorizeError:
    def test_onedrive_auth_error_is_auth_revoked_terminal(self):
        from backend.core.connectors.providers.onedrive import OneDriveAuthError

        source = OneDriveSource
        error = source.categorize_error(OneDriveAuthError("token expired"))
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True

    def test_oauth_flow_error_is_auth_revoked(self):
        from backend.core.connectors.oauth.flow import OAuthFlowError

        source = OneDriveSource
        error = source.categorize_error(OAuthFlowError("refresh failed"))
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True

    def test_http_401_is_auth_revoked(self):
        source = OneDriveSource
        error = source.categorize_error(_make_httpx_status_error(401))
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True

    def test_http_403_is_permission_drift(self):
        source = OneDriveSource
        error = source.categorize_error(_make_httpx_status_error(403))
        assert error.kind == ConnectorErrorKind.PERMISSION_DRIFT.value
        assert error.is_terminal is True

    def test_http_404_is_folder_not_found(self):
        source = OneDriveSource
        error = source.categorize_error(_make_httpx_status_error(404))
        assert error.kind == ConnectorErrorKind.FOLDER_NOT_FOUND.value

    def test_http_429_with_retry_after_header(self):
        source = OneDriveSource
        error = source.categorize_error(
            _make_httpx_status_error(429, headers={"Retry-After": "60"})
        )
        assert error.kind == ConnectorErrorKind.RATE_LIMITED.value
        assert error.is_terminal is False
        assert error.retry_after == 60.0

    def test_http_503_is_upstream_5xx(self):
        source = OneDriveSource
        error = source.categorize_error(_make_httpx_status_error(503))
        assert error.kind == ConnectorErrorKind.UPSTREAM_5XX.value
        assert error.is_terminal is False

    def test_request_error_is_network(self):
        import httpx

        source = OneDriveSource
        error = source.categorize_error(
            httpx.ConnectError("connection refused", request=httpx.Request("GET", "https://x"))
        )
        assert error.kind == ConnectorErrorKind.NETWORK.value
        assert error.is_terminal is False


def _make_httpx_status_error(status_code: int, headers: dict[str, str] | None = None) -> Any:
    """Build an httpx.HTTPStatusError with the given status + headers."""
    import httpx

    request = httpx.Request("GET", "https://graph.microsoft.com/v1.0/me/drive")
    response = httpx.Response(status_code=status_code, headers=headers or {}, request=request)
    return httpx.HTTPStatusError(f"scripted {status_code}", request=request, response=response)


# ---------------------------------------------------------------------
# Postgres
# ---------------------------------------------------------------------


class TestPostgresCategorizeError:
    def test_config_error_is_config_invalid(self):
        source = PostgresSource
        error = source.categorize_error(PostgresConfigError("missing host"))
        assert error.kind == ConnectorErrorKind.CONFIG_INVALID.value
        assert error.is_terminal is True

    def test_schema_error_is_schema_mismatch(self):
        source = PostgresSource
        error = source.categorize_error(PostgresSchemaError("table users does not exist"))
        assert error.kind == ConnectorErrorKind.SCHEMA_MISMATCH.value
        assert error.is_terminal is True

    def test_undefined_table_is_schema_mismatch(self):
        from psycopg2 import errors as pg_errors

        source = PostgresSource
        error = source.categorize_error(pg_errors.UndefinedTable("relation does not exist"))
        assert error.kind == ConnectorErrorKind.SCHEMA_MISMATCH.value
        assert error.is_terminal is True

    def test_insufficient_privilege_is_auth_revoked(self):
        from psycopg2 import errors as pg_errors

        source = PostgresSource
        error = source.categorize_error(
            pg_errors.InsufficientPrivilege("permission denied for table users")
        )
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True

    def test_query_canceled_is_upstream_5xx_transient(self):
        from psycopg2 import errors as pg_errors

        source = PostgresSource
        error = source.categorize_error(pg_errors.QueryCanceled("statement_timeout fired"))
        assert error.kind == ConnectorErrorKind.UPSTREAM_5XX.value
        assert error.is_terminal is False

    def test_operational_error_is_network_by_default(self):
        import psycopg2

        source = PostgresSource
        error = source.categorize_error(psycopg2.OperationalError("connection refused"))
        assert error.kind == ConnectorErrorKind.NETWORK.value
        assert error.is_terminal is False

    def test_operational_error_with_password_message_is_auth_revoked(self):
        import psycopg2

        source = PostgresSource
        error = source.categorize_error(
            psycopg2.OperationalError("password authentication failed for user reader")
        )
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True


# ---------------------------------------------------------------------
# Dispatch helper delegation
# ---------------------------------------------------------------------


class TestDispatchDelegation:
    def test_dispatch_delegates_to_source_when_passed(self):
        source = GoogleDriveSource
        error = categorize_connector_error(ConnectionError("boom"), source=source)
        assert error.kind == ConnectorErrorKind.NETWORK.value

    def test_dispatch_falls_back_when_no_source(self):
        # Pre-source-construction errors fall through to the generic
        # branch, which only knows about Fernet decryption + the
        # generic connection family.
        error = categorize_connector_error(ConnectionError("boom"))
        assert error.kind == ConnectorErrorKind.NETWORK.value

    def test_dispatch_invalid_token_no_source_is_credentials_corrupted(self):
        from cryptography.fernet import InvalidToken

        error = categorize_connector_error(InvalidToken())
        assert error.kind == ConnectorErrorKind.CREDENTIALS_CORRUPTED.value
        assert error.is_terminal is True

    def test_dispatch_unknown_no_source_is_unknown_transient(self):
        error = categorize_connector_error(ValueError("?"))
        assert error.kind == ConnectorErrorKind.UNKNOWN.value
        assert error.is_terminal is False


# ---------------------------------------------------------------------
# Security: retry_after caps + secret redaction
# ---------------------------------------------------------------------


class TestRetryAfterClamping:
    """Defends against a malicious upstream returning a huge
    `Retry-After` header to time-bomb the scheduler.
    """

    def test_huge_retry_after_clamped_to_max(self):
        # 999_999_999 seconds (~31 years) gets clamped to 24h.
        error = GoogleDriveSource.categorize_error(
            _make_drive_http_error(status=429, headers={"Retry-After": "999999999"})
        )
        assert error.retry_after == MAX_RETRY_AFTER_SECONDS

    def test_negative_retry_after_is_dropped(self):
        error = GoogleDriveSource.categorize_error(
            _make_drive_http_error(status=429, headers={"Retry-After": "-100"})
        )
        # Negative values are nonsense — drop them so the worker
        # falls back to its own backoff schedule.
        assert error.retry_after is None

    def test_nan_retry_after_is_dropped(self):
        error = GoogleDriveSource.categorize_error(
            _make_drive_http_error(status=429, headers={"Retry-After": "nan"})
        )
        assert error.retry_after is None

    def test_inf_retry_after_is_dropped(self):
        error = GoogleDriveSource.categorize_error(
            _make_drive_http_error(status=429, headers={"Retry-After": "inf"})
        )
        assert error.retry_after is None

    def test_onedrive_huge_retry_after_clamped(self):
        error = OneDriveSource.categorize_error(
            _make_httpx_status_error(429, headers={"Retry-After": "9999999999"})
        )
        assert error.retry_after == MAX_RETRY_AFTER_SECONDS


class TestSecretRedaction:
    """`error.message` lands in operator-visible columns and logs.
    Credential-shaped substrings must be stripped before persistence.

    Sentinel strings here are deliberately obvious test fixtures
    (`SENTINEL-PASSWORD-NOT-A-REAL-CREDENTIAL`) so secret-scanners
    don't flag them as leaked credentials.
    """

    _SENTINEL_PASSWORD = "SENTINEL-PASSWORD-NOT-A-REAL-CREDENTIAL"
    # Shaped like a Google API key prefix but obviously synthetic.
    _SENTINEL_GOOGLE_KEY = "AIza" + "0" * 35
    # Shaped like a Google OAuth token but obviously synthetic.
    _SENTINEL_OAUTH_TOKEN = "ya29.SENTINEL-NOT-A-REAL-TOKEN"

    def test_libpq_password_kv_redacted(self):
        # libpq emits "password=<value>" in connection-string errors.
        result = redact_secrets(
            f"connection failed: host=db password={self._SENTINEL_PASSWORD} user=reader"
        )
        assert self._SENTINEL_PASSWORD not in result
        assert "[REDACTED]" in result
        assert "host=db" in result  # operator-readable detail preserved

    def test_url_userinfo_redacted(self):
        result = redact_secrets(
            f"could not connect to postgres://user:{self._SENTINEL_PASSWORD}@db.example.com/app"
        )
        assert self._SENTINEL_PASSWORD not in result
        assert "user" not in result.split("@")[0].split("://")[-1]
        assert "db.example.com" in result

    def test_google_api_key_redacted(self):
        result = redact_secrets(f"invalid key {self._SENTINEL_GOOGLE_KEY}")
        assert "AIza" not in result
        assert "[REDACTED]" in result

    def test_bearer_token_redacted(self):
        result = redact_secrets(f"Authorization: Bearer {self._SENTINEL_OAUTH_TOKEN}")
        # Either the bearer pattern OR the ya29 pattern catches it.
        assert "ya29" not in result or "[REDACTED]" in result

    def test_aws_access_key_id_redacted(self):
        """AKIA-prefixed IAM access key IDs surface in S3 error
        responses (InvalidAccessKeyId / SignatureDoesNotMatch). The
        ID is not itself secret but identifies the IAM principal —
        compliance contexts treat it as sensitive."""
        result = redact_secrets("Error: The AWS Access Key Id AKIAIOSFODNN7EXAMPLE is invalid")
        assert "AKIAIOSFODNN7EXAMPLE" not in result
        assert "[REDACTED]" in result

    def test_aws_sts_session_key_redacted(self):
        """ASIA-prefixed STS session keys follow the same shape and
        must redact through the same pattern."""
        result = redact_secrets("Signature mismatch for ASIASJ7QWAKEYM5XYZ12")
        assert "ASIASJ7QWAKEYM5XYZ12" not in result
        assert "[REDACTED]" in result

    @pytest.mark.parametrize(
        ("message", "secret", "kept"),
        [
            (
                "Client error '401' for url 'https://kenpom.com/api.php?endpoint=ratings"
                "&api_key=k3y-value-123&y=2027'",
                "k3y-value-123",
                "endpoint=ratings",
            ),
            (
                "403 for https://storage.example.com/blob?sv=2024&sig=abcDEF123%2Bxyz",
                "abcDEF123%2Bxyz",
                "sv=2024",
            ),
            (
                "request failed, Authorization: Token s3cr3t-header-value",
                "s3cr3t-header-value",
                "request failed",
            ),
            (
                "invalid token " + "eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl",
                "eyJzdWIiOiIxMjMifQ",
                "invalid token",
            ),
            (
                "Slack rejected " + "xoxb" + "-1234567890-abcdefghij",
                "1234567890-abcdefghij",
                "Slack",
            ),
            (
                "GitHub rejected " + "ghp" + "_abcdefghijklmnop1234",
                "abcdefghijklmnop1234",
                "GitHub",
            ),
            ("bad key " + "sk" + "-proj-abcdefghij123456", "abcdefghij123456", "bad key"),
        ],
    )
    def test_token_shapes_in_urls_headers_and_keys_are_redacted(self, message, secret, kept):
        result = redact_secrets(message)

        assert secret not in result
        assert "[REDACTED]" in result
        assert kept in result

    def test_postgres_categorize_error_redacts_message(self):
        import psycopg2

        error = PostgresSource.categorize_error(
            psycopg2.OperationalError(
                f'connection to server failed: password={self._SENTINEL_PASSWORD} host="db"'
            )
        )
        assert error.message is not None
        assert self._SENTINEL_PASSWORD not in error.message


def _make_op_error_with_pgcode(message: str, pgcode: str) -> Any:
    """Build a psycopg2.OperationalError with a stamped pgcode.

    `pgcode` is a read-only descriptor on the real exception, so the
    only way to script it for tests is to subclass and override.
    """
    import psycopg2

    class _ScriptedOpError(psycopg2.OperationalError):
        pass

    # Override the descriptor on the subclass — instances now read
    # pgcode from the class attribute.
    _ScriptedOpError.pgcode = pgcode  # type: ignore[assignment]
    return _ScriptedOpError(message)


class TestPostgresPgcodeAuth:
    def test_operational_error_with_pgcode_28P01_is_auth_revoked(self):
        # libpq could emit a non-English message; the pgcode is the
        # locale-stable signal.
        exc = _make_op_error_with_pgcode(
            "FEHLER: Passwort-Authentifizierung fehlgeschlagen",
            pgcode="28P01",  # invalid_password
        )
        error = PostgresSource.categorize_error(exc)
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
        assert error.is_terminal is True

    def test_operational_error_with_pgcode_28000_is_auth_revoked(self):
        exc = _make_op_error_with_pgcode("invalid auth", pgcode="28000")
        error = PostgresSource.categorize_error(exc)
        assert error.kind == ConnectorErrorKind.AUTH_REVOKED.value
