"""Shared OpenSearch client helper.

Mirrors the ``redis_client.py`` pattern — process-local lazy singleton
that every consumer (indexer workers, search endpoints, admin health
checks) reaches for without caring about construction details.

Every caller short-circuits on ``settings.opensearch_enabled is
False`` so deployments can run with OpenSearch absent.

``get_search_client()`` returns ``None`` when OpenSearch is disabled
so callers match on presence rather than trapping on connection
errors. ``ping()`` is a boolean-returning convenience that never
raises — it's meant for the admin health dashboard.
"""

from __future__ import annotations

import logging

from backend.config import settings

logger = logging.getLogger(__name__)

_client = None  # Typed Optional[OpenSearch] — kept loose to avoid import cost when disabled.


def get_search_client():
    """Return a process-local OpenSearch client, or None when disabled.

    The client is constructed on first call. ``opensearch-py`` holds
    a connection pool internally, so a singleton matches that
    library's intended usage pattern. Returns ``None`` if
    ``settings.opensearch_enabled`` is false — callers MUST treat
    ``None`` as "OpenSearch is not available" and fall back to
    whatever no-op/error behavior they want (indexer PRs skip;
    query PRs return 503; health dashboard marks unavailable).
    """
    global _client
    if not settings.opensearch_enabled:
        return None
    if _client is None:
        # Lazy import — keeps ``opensearch-py`` off the import path
        # for deployments that never enable search, and keeps the
        # test surface clean for modules that just want config.
        from opensearchpy import OpenSearch

        http_auth = None
        if settings.opensearch_user or settings.opensearch_password:
            http_auth = (settings.opensearch_user, settings.opensearch_password)
        _client = OpenSearch(
            hosts=[settings.opensearch_url],
            http_auth=http_auth,
            verify_certs=settings.opensearch_verify_certs,
            # Short timeouts — long hangs here block the API request
            # that happens to touch search; better to fail fast and
            # surface the outage on the health dashboard.
            timeout=5,
            max_retries=1,
            retry_on_timeout=False,
        )
    return _client


def reset_search_client() -> None:
    """Drop the cached client. For tests + config reloads only."""
    global _client
    _client = None


# Hosts whose connect-success would let an attacker exfiltrate cloud
# credentials or hit internal orchestration APIs via a compromised
# admin session. Cluster operators legitimately point opensearch_url
# at internal docker hostnames (`opensearch`, `localhost`), so we
# can't do the strict "public IP only" validation the custom-provider
# URL path does — but we absolutely must block metadata services.
_METADATA_HOSTNAMES = {
    "metadata.google.internal",
    "metadata",
    "metadata.gce",
}
_METADATA_IPS = {
    "169.254.169.254",  # AWS / GCP / Azure IMDS
    "fd00:ec2::254",  # AWS IPv6 IMDS
}


def validate_opensearch_url(url: str) -> tuple[bool, str]:
    """Return (ok, reason) for the admin-proposed OpenSearch URL.

    Intentionally lighter than ``is_safe_provider_url`` for the
    custom-provider path: internal docker hostnames + private IPs
    are legitimate here (the bundled container is at
    ``http://opensearch:9200``). The only hard block is cloud
    metadata hosts, which an attacker with admin could otherwise use
    to pivot from a compromised session.
    """
    from urllib.parse import urlparse

    if not url:
        return False, "empty url"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, f"scheme must be http(s), got {parsed.scheme!r}"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "missing host"
    if host in _METADATA_HOSTNAMES:
        return False, f"metadata service host {host!r}"
    if host in _METADATA_IPS:
        return False, f"metadata service ip {host!r}"
    return True, "ok"


def ping() -> bool:
    """Return True iff OpenSearch answers a ping within the client
    timeout. Never raises — the admin health check composes a
    ``HealthCheck`` off this result and wants a boolean answer."""
    if not settings.opensearch_enabled:
        return False
    try:
        client = get_search_client()
        if client is None:  # pragma: no cover — defensive
            return False
        return bool(client.ping())
    except Exception as exc:
        # WARNING level — the admin health tile surfaces only the
        # boolean result, so the exception detail (connection
        # refused, TLS error, 401, etc.) belongs in the log where
        # operators can actually act on it. Strip newlines from the
        # message so a malicious opensearch_url can't inject forged
        # log entries through an exception string the admin just set.
        sanitized = str(exc).replace("\n", " ").replace("\r", " ")
        logger.warning("OpenSearch ping failed: %s", sanitized)
        return False


__all__ = [
    "get_search_client",
    "ping",
    "reset_search_client",
    "validate_opensearch_url",
]
