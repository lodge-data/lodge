"""What an organization data export contains, and what it never contains.

Tables come from the live database catalog, not from model metadata: every
ordinary table in ``public`` with a ``tenant_id`` column is exported in full,
so a table or column added by any migration is included without anyone
remembering to list it here.

Secrets are excluded three ways:

* ``SECRET_COLUMNS`` names every credential column by table.
* The compliance export's own exclusions (``TENANT_EXPORT_MANIFEST``) apply
  too, so both exports withhold the same values.
* Any other column whose name looks like a credential is withheld unless
  ``REVIEWED_COLUMNS`` says why it is safe. A new ``client_secret`` column is
  therefore withheld by default, and the contract test fails until someone
  classifies it.

Every withheld column is listed per table in the archive's manifest, so the
archive says exactly what it omits.
"""

from __future__ import annotations

import base64
import functools
import math
import posixpath
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import quote_ident

#: Column names that look like a credential. Matching columns are withheld
#: unless listed in ``REVIEWED_COLUMNS``.
CREDENTIAL_NAME = re.compile(
    r"secret|passw|cipher|credential|encrypt|private_key|hmac|totp|recovery_code|token|nonce"
    r"|code_hash|header_value|salt|dsn"
    # A key itself, but not the id, fingerprint or timestamp that names one.
    r"|(?:api|access|signing)_key(?!_(?:ids?|fingerprint|updated_at)\b)",
    re.IGNORECASE,
)

#: Credential columns, by table. Never exported.
SECRET_COLUMNS: Mapping[str, frozenset[str]] = {
    "access_view_sessions": frozenset({"token_hash"}),
    "alert_channels": frozenset({"auth_token_encrypted"}),
    "api_keys": frozenset({"key_hash"}),
    "app_ide_sessions": frozenset({"exchange_token_hash"}),
    "asset_embed_tokens": frozenset({"token_hash"}),
    "asset_share_links": frozenset({"token_hash", "password_hash"}),
    "audit_destinations": frozenset({"hmac_secret", "auth_header_value"}),
    "connector_accounts": frozenset({"credentials_encrypted"}),
    "connector_configs": frozenset({"credentials_encrypted"}),
    "guest_credentials": frozenset(
        {
            "password_hash",
            "totp_secret_encrypted",
            "recovery_codes_hashed",
            "last_totp_step",
            "pending_password_hash",
            "pending_totp_secret_encrypted",
            "pending_recovery_codes_hashed",
        }
    ),
    "guest_sessions": frozenset({"token_hash"}),
    "guest_sign_in_links": frozenset({"token_hash"}),
    "machine_intake_sources": frozenset({"token_hash"}),
    "managed_pipeline_external_trigger_credentials": frozenset({"secret_encrypted"}),
    "model_compute_runners": frozenset({"token_hash"}),
    "oauth_grants": frozenset({"code_hash"}),
    "oauth_refresh_tokens": frozenset({"token_hash"}),
    "ontology_extraction_batches": frozenset({"runner_token", "dispatch_reservation_token"}),
    "public_app_access_policies": frozenset({"shared_secret_encrypted"}),
    "public_app_publications": frozenset({"token_hash", "token_nonce"}),
    "public_app_viewer_sessions": frozenset({"token_hash"}),
    "self_serve_signups": frozenset({"token_hash"}),
    "tenant_custom_domains": frozenset({"verification_token"}),
    "tenant_oidc_configs": frozenset({"client_secret_encrypted"}),
    "tenant_oidc_domain_verifications": frozenset({"challenge_token"}),
    "tenant_secrets": frozenset({"ciphertext"}),
    "user_email_identities": frozenset({"credentials_encrypted"}),
    "users": frozenset({"hashed_password"}),
    "webhook_subscriptions": frozenset({"secret"}),
}

#: Columns whose names look like a credential but are not one, with the reason.
REVIEWED_COLUMNS: Mapping[str, str] = {
    "lease_token": "Worker lease fencing identifier; grants no access outside the running job.",
    "lifecycle_claim_token": "Worker claim fencing identifier; grants no access.",
    "generation_token": "Fencing identifier for one queued generation; grants no access.",
    "token_prefix": "The short prefix the product displays to identify a key; cannot sign in.",
    "token_count": "Number of language-model tokens in a chunk.",
    "token_budget": "Language-model token allowance for an agent goal.",
    "tokens_used": "Language-model tokens an agent goal has used.",
    "input_tokens": "Language-model input token usage.",
    "output_tokens": "Language-model output token usage.",
    "cached_input_tokens": "Language-model cached input token usage.",
    "token_id": "Identifier of a token record, not the token.",
    "embed_token_id": "Identifier of an embed token record, not the token.",
    "is_secret": "Flag naming which configuration values are secret; those values are withheld.",
    "secret_hint": "Masked hint the product already shows administrators; not the secret.",
    "encryption_key_fingerprint": "Short key fingerprint; the key cannot be derived from it.",
    "credentials_saved_by": "The user who last saved connector credentials, not the credentials.",
    "force_password_change": "Whether a person must choose a new password at next sign-in.",
}

#: Values withheld row by row: ``column`` is replaced by NULL where the named
#: flag column is true.
SECRET_VALUE_REDACTIONS: Mapping[str, Mapping[str, str]] = {
    "tenant_config_overrides": {"value": "is_secret"},
}

#: The organization row itself has no ``tenant_id``; it is exported with the
#: compliance export's exclusions (billing account identifiers).
TENANT_TABLE = "tenants"


@dataclass(frozen=True)
class FileSource:
    """A table whose rows point at original bytes the organization stored."""

    table: str
    key_column: str
    name_columns: tuple[str, ...]
    default_name: str
    #: A column holding the file's format, appended as its extension.
    extension_column: str | None = None


#: Original files exported into ``files/<table>/<row id>/<name>``. Videos and
#: uploaded spreadsheets are ``files`` rows, so they are covered by that source.
FILE_SOURCES: tuple[FileSource, ...] = (
    FileSource("documents", "original_blob_key", ("source_path", "title"), "document"),
    FileSource("files", "blob_key", ("filename", "name"), "file"),
    FileSource("document_workspaces", "blob_key", ("name",), "document", "format"),
    FileSource("document_workspace_attachments", "blob_key", ("filename",), "attachment"),
    FileSource("asset_avatars", "object_key", (), "avatar"),
    FileSource("hive_raw_envelopes", "blob_key", (), "envelope"),
    FileSource("app_template_screenshots", "object_key", (), "screenshot"),
)

#: Stored objects that are not original files, with the reason. Their rows
#: are still exported; their bytes are derived from data the archive holds.
DERIVED_OBJECT_COLUMNS: Mapping[str, str] = {
    "data_table_files.parquet_object_key": "Internal storage of data table rows, exported as rows.",
    "data_table_identity_file_indexes.parquet_object_key": "Internal index of data table rows.",
    "data_table_transactions.parquet_object_key": "Internal storage of data table versions.",
    "data_table_transactions.delta_object_key": "Internal storage of data table versions.",
    "data_tables.archived_parquet_key": "Cold storage of data table rows, exported as rows.",
    "library_transfers.archive_key": "Generated download of Library items already exported.",
    "model_inference_requests.input_object_key": "Staged model input for one inference request.",
    "model_inference_requests.output_object_key": "Model output staged for one inference request.",
    "network_graph_artifact_requests.blob_key": "Rendered graph image derived from records.",
    "site_model_entity_geometries.storage_path": "Geometry derived from an exported source file.",
    "tenant_exports.storage_key": "Encrypted operator backup of the same records.",
    "tenant_data_exports.archive_key": "An earlier data export; exports never contain exports.",
    "video_storyboards.blob_key": "Preview frames generated from an exported video.",
    "web_crawl_fetches.raw_blob_key": "Copy of a public web page fetched by the crawler.",
    "web_crawl_fetches.text_blob_key": "Text extracted from a crawled public web page.",
    "web_crawl_fetches.markdown_blob_key": "Text extracted from a crawled public web page.",
    "web_crawl_fetches.structured_blob_key": "Data extracted from a crawled public web page.",
    "web_crawl_host_policies.robots_blob_key": "Copy of a public website's robots.txt.",
    "workspace_thumbnails.object_key": "Preview image rendered from a workspace.",
}

_CATALOG_SQL = text(
    """
    SELECT c.relname,
           array_agg(a.attname::text ORDER BY a.attnum) AS columns
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE c.relkind IN ('r', 'p')
      AND NOT c.relispartition
      AND EXISTS (
          SELECT 1 FROM pg_attribute t
          WHERE t.attrelid = c.oid AND t.attname = 'tenant_id' AND NOT t.attisdropped
      )
      AND NOT EXISTS (SELECT 1 FROM public.data_tables d WHERE d.pg_table_name = c.relname)
    GROUP BY c.relname
    ORDER BY c.relname
    """
)


@dataclass(frozen=True)
class ExportTable:
    name: str
    columns: tuple[str, ...]
    withheld: tuple[str, ...]


@functools.cache
def _compliance_exclusions() -> dict[str, frozenset[str]]:
    from backend.modules.compliance.tenant_export import TENANT_EXPORT_MANIFEST

    exclusions: dict[str, frozenset[str]] = {}
    for spec in TENANT_EXPORT_MANIFEST:
        name = spec.model.__tablename__  # type: ignore[attr-defined]
        exclusions[name] = exclusions.get(name, frozenset()) | spec.exclude
    return exclusions


def withheld_columns(table: str, columns: tuple[str, ...]) -> tuple[str, ...]:
    """The columns of ``table`` the export never contains."""

    explicit = SECRET_COLUMNS.get(table, frozenset()) | _compliance_exclusions().get(
        table, frozenset()
    )
    return tuple(
        column
        for column in columns
        if column in explicit
        or (CREDENTIAL_NAME.search(column) is not None and column not in REVIEWED_COLUMNS)
    )


def table_columns(session: Session, table: str) -> tuple[str, ...]:
    """The live columns of ``public.<table>``, in table order."""

    return tuple(
        session.execute(
            text(
                "SELECT a.attname::text FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public' "
                "WHERE c.relname = :table AND a.attnum > 0 AND NOT a.attisdropped "
                "ORDER BY a.attnum"
            ),
            {"table": table},
        ).scalars()
    )


def export_tables(session: Session) -> list[ExportTable]:
    """Every organization-scoped table in the database, plus ``tenants`` first."""

    tables: list[ExportTable] = []
    tenant_columns = table_columns(session, TENANT_TABLE)
    tables.append(
        ExportTable(TENANT_TABLE, tenant_columns, withheld_columns(TENANT_TABLE, tenant_columns))
    )
    for name, columns in session.execute(_CATALOG_SQL).all():
        cols = tuple(columns)
        tables.append(ExportTable(name, cols, withheld_columns(name, cols)))
    return tables


def table_rows_statement(table: ExportTable) -> str:
    """The SELECT for one table's rows; ``:tenant_id`` binds the organization."""

    redactions = SECRET_VALUE_REDACTIONS.get(table.name, {})
    selected: list[str] = []
    for column in table.columns:
        if column in table.withheld:
            continue
        quoted = quote_ident(column)
        flag = redactions.get(column)
        if flag is not None:
            selected.append(f"CASE WHEN {quote_ident(flag)} THEN NULL ELSE {quoted} END")
        else:
            selected.append(quoted)
    key = "id" if table.name == TENANT_TABLE else "tenant_id"
    return (
        f"SELECT {', '.join(selected) or 'NULL'} FROM public.{quote_ident(table.name)} "
        f"WHERE {quote_ident(key)} = :tenant_id"
    )


def json_value(value: Any) -> Any:
    """A JSON-safe rendering of one database value, without loss.

    Binary values are base64; decimals and non-finite floats are strings so no
    precision is lost; intervals are seconds. The archive manifest states these
    encodings.
    """

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, Mapping):
        return {str(key): json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [json_value(item) for item in value]
    to_list = getattr(value, "tolist", None)
    if callable(to_list):
        # Vector columns arrive as arrays whose str() abbreviates long values.
        return json_value(to_list())
    return str(value)


@dataclass(frozen=True)
class StoredFile:
    source: str
    row_id: str
    key: str
    path: str


@dataclass(frozen=True)
class ResolvedSource:
    """A file source with the columns this database actually has."""

    source: FileSource
    names: tuple[str, ...]
    extension: str | None
    live_only: bool


def _safe_name(raw: str | None, default: str) -> str:
    """A file name every operating system can extract, at most 180 UTF-8 bytes."""

    name = posixpath.basename((raw or "").replace("\\", "/"))
    name = "".join("_" if ord(char) < 32 or char in '<>:"|?*\x7f' else char for char in name)
    name = name.strip().strip(". ")
    name = name.encode("utf-8")[:180].decode("utf-8", "ignore").rstrip(". ")
    return name or default


def file_sources(session: Session) -> list[ResolvedSource]:
    """The file sources present in this database, resolved once per export."""

    resolved: list[ResolvedSource] = []
    for source in FILE_SOURCES:
        columns = table_columns(session, source.table)
        if source.key_column not in columns:
            continue
        resolved.append(
            ResolvedSource(
                source=source,
                names=tuple(name for name in source.name_columns if name in columns),
                extension=source.extension_column if source.extension_column in columns else None,
                live_only="deleted_at" in columns,
            )
        )
    return resolved


def _file_filter(resolved: ResolvedSource) -> str:
    live = " AND deleted_at IS NULL" if resolved.live_only else ""
    return (
        f"FROM public.{quote_ident(resolved.source.table)} WHERE tenant_id = :tenant_id "
        f"AND {quote_ident(resolved.source.key_column)} IS NOT NULL{live}"
    )


def count_files(session: Session, tenant_id: uuid.UUID, sources: list[ResolvedSource]) -> int:
    return sum(
        int(
            session.execute(
                text(f"SELECT count(*) {_file_filter(resolved)}"), {"tenant_id": tenant_id}
            ).scalar_one()
        )
        for resolved in sources
    )


def _stored_file(resolved: ResolvedSource, row: Any) -> StoredFile:
    row_id, key, *rest = row
    suffix = _safe_name(rest.pop(0), "") if resolved.extension else ""
    label = next((value for value in rest if value), None)
    name = _safe_name(label, resolved.source.default_name)
    if suffix and not name.lower().endswith(f".{suffix.lower()}"):
        name = f"{name}.{suffix}"
    table = resolved.source.table
    return StoredFile(
        source=table, row_id=str(row_id), key=str(key), path=f"files/{table}/{row_id}/{name}"
    )


def file_page(
    session: Session,
    tenant_id: uuid.UUID,
    sources: list[ResolvedSource],
    *,
    after: tuple[str, str] | None,
    limit: int,
) -> list[StoredFile]:
    """The next ``limit`` original files after ``after`` (source table, row id).

    Pages walk ``sources`` in order and each source by id, so a caller can
    read one short page per transaction and resume from the last file.
    """

    order = [resolved.source.table for resolved in sources]
    start = order.index(after[0]) if after else 0
    page: list[StoredFile] = []
    for resolved in sources[start:]:
        source = resolved.source
        selected = ", ".join(
            quote_ident(column)
            for column in (
                "id",
                source.key_column,
                *([resolved.extension] if resolved.extension else []),
                *resolved.names,
            )
        )
        resume = after is not None and after[0] == source.table
        params: dict[str, Any] = {"tenant_id": tenant_id, "limit": limit - len(page)}
        if resume and after is not None:
            params["after"] = uuid.UUID(after[1])
        result = session.execute(
            text(
                f"SELECT {selected} {_file_filter(resolved)}"
                f"{' AND id > :after' if resume else ''} ORDER BY id LIMIT :limit"
            ),
            params,
        )
        page.extend(_stored_file(resolved, row) for row in result)
        if len(page) >= limit:
            break
    return page


__all__ = [
    "CREDENTIAL_NAME",
    "DERIVED_OBJECT_COLUMNS",
    "FILE_SOURCES",
    "REVIEWED_COLUMNS",
    "SECRET_COLUMNS",
    "SECRET_VALUE_REDACTIONS",
    "TENANT_TABLE",
    "ExportTable",
    "FileSource",
    "ResolvedSource",
    "StoredFile",
    "count_files",
    "export_tables",
    "file_page",
    "file_sources",
    "json_value",
    "table_columns",
    "table_rows_statement",
    "withheld_columns",
]
