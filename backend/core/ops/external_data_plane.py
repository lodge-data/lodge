"""Credential-safe validation for Lodge's external data-plane topology."""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlparse

LOCAL_SERVICE_HOSTS = frozenset(
    {"", "localhost", "127.0.0.1", "::1", "db", "redis", "opensearch"}
)


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _hostname(value: str) -> str:
    return (urlparse(value).hostname or "").lower()


def validate_external_environment(environment: Mapping[str, str]) -> list[str]:
    """Return safe, credential-free validation failures for one service env."""
    errors: list[str] = []
    for key, schemes in (
        ("LODGE_DATABASE_URL", {"postgres", "postgresql", "postgresql+asyncpg"}),
        ("LODGE_PGVECTOR_CONNECTION_STRING", {"postgres", "postgresql"}),
        ("LODGE_REDIS_URL", {"redis", "rediss"}),
    ):
        value = str(environment.get(key) or "").strip()
        parsed = urlparse(value)
        if not value:
            errors.append(f"{key} is required")
        elif parsed.scheme not in schemes:
            errors.append(f"{key} has an unsupported URL scheme")
        elif _hostname(value) in LOCAL_SERVICE_HOSTS:
            errors.append(f"{key} still points at local Compose infrastructure")

    backend = str(environment.get("LODGE_OBJECT_STORAGE_BACKEND") or "").strip().lower()
    if backend == "azure":
        container = str(environment.get("LODGE_OBJECT_STORAGE_AZURE_CONTAINER") or "").strip()
        account_url = str(
            environment.get("LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL") or ""
        ).strip()
        connection_string = str(
            environment.get("LODGE_OBJECT_STORAGE_AZURE_CONNECTION_STRING") or ""
        ).strip()
        if not container:
            errors.append("LODGE_OBJECT_STORAGE_AZURE_CONTAINER is required")
        if not account_url and not connection_string:
            errors.append(
                "LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL or "
                "LODGE_OBJECT_STORAGE_AZURE_CONNECTION_STRING is required"
            )
        if account_url and urlparse(account_url).scheme != "https":
            errors.append("LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL must use https")
    elif backend == "s3":
        if not str(environment.get("LODGE_OBJECT_STORAGE_S3_BUCKET") or "").strip():
            errors.append("LODGE_OBJECT_STORAGE_S3_BUCKET is required")
    else:
        errors.append("LODGE_OBJECT_STORAGE_BACKEND must be 'azure' or 's3'")

    if _truthy(str(environment.get("LODGE_OPENSEARCH_ENABLED") or "false")):
        opensearch_url = str(environment.get("LODGE_OPENSEARCH_URL") or "").strip()
        if not opensearch_url:
            errors.append("LODGE_OPENSEARCH_URL is required when OpenSearch is enabled")
        elif _hostname(opensearch_url) in LOCAL_SERVICE_HOSTS:
            errors.append("LODGE_OPENSEARCH_URL still points at local Compose infrastructure")
    return errors


__all__ = ["validate_external_environment"]
