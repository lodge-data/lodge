"""PyIceberg catalog wiring for the Iceberg DataTable storage engine.

A single ``SqlCatalog`` backed by the existing Postgres (its bookkeeping
tables isolated in the ``iceberg_catalog`` schema via the connection
``search_path``) plus the object-storage FileIO config. Lazily constructed
once per process and cached; tests can pass ad-hoc settings to get a fresh,
un-cached catalog (the same escape hatch ``get_object_storage()`` offers).
PyIceberg is imported lazily inside the builder so importing this module stays
cheap and side-effect-free while the engine is disabled.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import TYPE_CHECKING, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from backend.config import settings as _default_settings
from backend.core.db.app_role import grant_schema_privileges
from backend.core.db.urls import owner_database_url
from backend.core.security.sql_safety import quote_ident, validate_identifier

if TYPE_CHECKING:
    from pyiceberg.catalog.sql import SqlCatalog

    from backend.config import Settings

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_cached_catalog: Optional["SqlCatalog"] = None
_warned_encryption = False


class IcebergNotEnabledError(RuntimeError):
    """Raised when the catalog is requested while ``iceberg_enabled`` is False.
    A caller hitting this is a wiring bug (it should have checked the flag and
    routed to the native engine), so fail loudly rather than silently."""


def _sync_uri(cfg: "Settings") -> str:
    """Sync SQLAlchemy URL for the catalog metadata store. Mirrors
    ``migrations/env.py``: PyIceberg's ``SqlCatalog`` needs a sync driver, so
    drop the ``+asyncpg`` the app uses for its async engine."""
    raw = (cfg.iceberg_catalog_uri or cfg.database_url or "").strip()
    if not raw:
        raise RuntimeError(
            "No database_url / iceberg_catalog_uri configured for the Iceberg catalog"
        )
    return raw.replace("+asyncpg", "")


def _owner_sync_uri(cfg: "Settings") -> str:
    """The catalog store's URL as the schema owner.

    A dedicated ``iceberg_catalog_uri`` is used as-is. Otherwise the catalog
    rides on the application database, whose owner is the migration role.
    """
    if (cfg.iceberg_catalog_uri or "").strip():
        return _sync_uri(cfg)
    return owner_database_url(cfg)


def _with_search_path(uri: str, schema: str) -> str:
    """Append the libpq ``options=-csearch_path=<schema>`` parameter so
    PyIceberg's catalog tables are created in and read from the dedicated
    schema. SQLAlchemy forwards unknown query params to the DBAPI connect()
    call, and psycopg2 passes ``options`` straight to libpq."""
    parts = urlsplit(uri)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    search_path_opt = f"-csearch_path={schema}"
    existing = query.get("options", "")
    if existing:
        if "search_path" not in existing:
            query["options"] = f"{existing} {search_path_opt}"
    else:
        query["options"] = search_path_opt
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _ensure_schema(base_uri: str, schema: str) -> None:
    """Create the catalog schema if absent so PyIceberg's first-use
    ``create_all`` (which targets the ``search_path`` schema) has somewhere to
    land. Idempotent; a no-op once the ``CREATE SCHEMA`` migration has run, but
    keeps the catalog self-bootstrapping in fresh/test databases."""
    from sqlalchemy import create_engine, text

    engine = create_engine(base_uri)
    try:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {quote_ident(schema)}"))
    finally:
        engine.dispose()


def _connecting_role(uri: str) -> str | None:
    """The role a connection on ``uri`` acts as, read from the URL alone.

    A ``-c role=<name>`` startup option wins over the login user. Read without
    connecting: the catalog reaches its serving database lazily.
    """
    from sqlalchemy.engine import make_url

    url = make_url(uri)
    options = url.query.get("options", "")
    if isinstance(options, tuple):
        options = " ".join(options)
    match = re.search(r"-c\s*role=(\S+)", options)
    return match.group(1) if match else url.username


def _grant_runtime_role(owner_uri: str, schema: str, runtime_uri: str) -> None:
    """Grant the serving role the catalog schema when it is not the owner.

    Role provisioning only covers schemas that exist when it runs; a catalog
    schema bootstrapped later would otherwise be unreachable to the runtime.
    """
    from sqlalchemy import create_engine, text

    runtime_role = _connecting_role(runtime_uri)
    if runtime_role is None:
        return
    engine = create_engine(owner_uri)
    try:
        with engine.begin() as conn:
            if conn.execute(text("SELECT current_user")).scalar_one() != runtime_role:
                grant_schema_privileges(conn, schema, runtime_role)
    finally:
        engine.dispose()


def _maybe_warn_encryption(cfg: "Settings") -> None:
    """Log a one-time reminder that the Iceberg warehouse relies on
    storage-layer encryption (bucket-default SSE on S3) rather than Lodge's
    Fernet wrapper, which it bypasses. Complements ``get_object_storage``'s
    unencrypted-Fernet warning so operators make a conscious choice."""
    global _warned_encryption
    if _warned_encryption or cfg.object_storage_backend != "s3":
        return
    _warned_encryption = True
    logger.warning(
        "Iceberg warehouse objects are written/read directly by PyIceberg and "
        "bypass Lodge's Fernet at-rest encryption. Configure bucket-level "
        "default encryption (SSE-S3 or SSE-KMS) on the object-storage bucket "
        "so warehouse data is encrypted at rest."
    )


def _build_catalog(cfg: "Settings") -> "SqlCatalog":
    from pyiceberg.catalog.sql import SqlCatalog

    from backend.core.tables.iceberg.catalog_security import install_catalog_row_security
    from backend.core.tables.iceberg.fileio import build_catalog_properties, warehouse_location

    schema = validate_identifier(cfg.iceberg_catalog_schema, "iceberg_catalog_schema")
    base_uri = _sync_uri(cfg)
    _maybe_warn_encryption(cfg)
    shared = {"warehouse": warehouse_location(cfg), **build_catalog_properties(cfg)}
    # The schema and PyIceberg's bookkeeping tables are schema objects: create
    # them, and their tenant row security, as the owner, then serve the catalog
    # as the runtime role, which the schema's default privileges grant row
    # access to and the policy polices.
    # get_catalog caches the built catalog, so this runs once per process.
    owner_uri = _owner_sync_uri(cfg)
    _ensure_schema(owner_uri, schema)
    bootstrap = SqlCatalog(
        cfg.iceberg_catalog_name, uri=_with_search_path(owner_uri, schema), **shared
    )
    try:
        with bootstrap.engine.begin() as connection:
            install_catalog_row_security(connection, schema)
    finally:
        bootstrap.engine.dispose()
    _grant_runtime_role(owner_uri, schema, base_uri)
    return SqlCatalog(cfg.iceberg_catalog_name, uri=_with_search_path(base_uri, schema), **shared)


def get_catalog(settings: Optional["Settings"] = None) -> "SqlCatalog":
    """Return the configured PyIceberg catalog.

    ``settings`` is optional so tests can pass an ad-hoc ``Settings`` without
    poisoning the process-global cache (same contract as
    ``get_object_storage``); production callers leave it unset and share the
    cached catalog. Raises :class:`IcebergNotEnabledError` when
    ``iceberg_enabled`` is False.
    """
    cfg = settings or _default_settings
    if not cfg.iceberg_enabled:
        raise IcebergNotEnabledError(
            "Iceberg storage engine is disabled; set LODGE_ICEBERG_ENABLED=true to enable it."
        )
    if settings is not None:
        return _build_catalog(cfg)
    global _cached_catalog
    if _cached_catalog is None:
        with _lock:
            if _cached_catalog is None:
                _cached_catalog = _build_catalog(cfg)
    return _cached_catalog
