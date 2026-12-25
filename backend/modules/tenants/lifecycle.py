"""Tenant deletion + data export.

Two deliberately-paired operations:

* :func:`export_tenant_data` — produce a JSON-safe bundle of every
  row in every tenant-scoped table for a given tenant. Used as the
  before-purge backup and as a GDPR-style "everything we hold on
  this tenant" export.
* :func:`purge_tenant` — hard-delete every row in every tenant-
  scoped table for a given tenant, then delete the tenant row
  itself. Pre-requires the tenant to be soft-deleted (status =
  ``deleted``) so an operator can never go straight from active
  to gone.

**Why pair them**: a hard-delete without an export escape hatch
is dangerous — operators inevitably need a "what was in there
before I purged it?" answer (compliance audit, customer dispute,
accidental purge recovery). Shipping them together makes the
export a hard precondition surface rather than a separate
add-on.

**Export** walks ``SQLModel.metadata.tables`` for tables with a
``tenant_id`` column and reads rows where ``tenant_id = :id``.

**Purge** asks the database instead (``lodge_purge_tenant_rows``, migration
0954), because the application's models do not describe every table: raw-SQL
tables and the ``lodge_private`` schema are found in the catalog, along with
tables that hold the tenant's rows only through a project or a foreign key.
The ``tenant_id`` columns mostly carry no foreign key to ``tenants``, so
deleting the tenant row alone would orphan rather than cascade. The purge
then counts again (``lodge_tenant_row_counts``) and fails if anything is left.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Row
from sqlmodel import Session, SQLModel
from sqlmodel import select as sql_select

from backend.core.db.tenant_policies import HASH_CHAINED_TABLES
from backend.models.base import utcnow
from backend.models.tenants.tenants import Tenant
from backend.modules.events.bus import build_domain_event, publish_and_persist

logger = logging.getLogger(__name__)


# Per-table row cap on export. Real tenants can have thousands of
# rows per table (e.g. domain_events, asset_materializations);
# capping at 10K bounds the JSON size + memory while still
# exporting the full row set for any reasonable-sized tenant. The
# bundle reports ``truncated`` per table so consumers know when
# they hit the limit.
_DEFAULT_MAX_ROWS_PER_TABLE = 10_000


# Tables NOT scoped by tenant_id but still relevant for export.
# The ``tenants`` table itself ships in the bundle so the export
# is self-describing — a consumer can see the tenant's metadata
# without needing a separate API call.
_NON_SCOPED_TABLES_TO_INCLUDE = {"tenants"}

TENANT_PURGED_VERB = "tenant.purged"

# Tenant-scoped tables a purge keeps: deleting a row from a hash chain breaks
# the link to the next row, and the verifier then reports tampering forever.
# The audit trail also has to outlive the tenant it describes. A Growth trial
# record keeps its email so the same person cannot start a second trial; the
# tenant row's deletion sets its tenant link to NULL.
RETAINED_ON_PURGE: dict[str, str] = {
    **HASH_CHAINED_TABLES,
    "growth_trials": "one Growth trial per email must outlive the organization",
}


class TenantLifecycleError(Exception):
    """Base error for tenant-lifecycle operations."""


class TenantPurgeIncompleteError(TenantLifecycleError):
    """Raised when rows keyed to a purged tenant are still there afterwards."""

    def __init__(self, tenant_id: uuid.UUID, remaining: dict[str, int]) -> None:
        self.remaining = remaining
        tables = ", ".join(f"{table} ({count})" for table, count in sorted(remaining.items()))
        super().__init__(f"Purge of tenant {tenant_id} left rows in {tables}")


class TenantNotPurgeableError(TenantLifecycleError):
    """Raised when :func:`purge_tenant` targets a tenant that is
    not in the ``deleted`` state. Hard-delete from active /
    suspended is rejected — the operator must soft-delete first
    (which marks the tenant in the admin UI + emits an event)
    before a purge can run."""


@dataclass(frozen=True)
class TableExport:
    """One table's worth of rows in the export bundle."""

    table: str
    row_count: int
    truncated: bool
    rows: list[dict[str, Any]]


@dataclass(frozen=True)
class ExportBundle:
    """Full export for one tenant.

    ``generated_at`` is a UTC ISO-8601 string so the bundle is
    self-describing without requiring metadata to be inferred
    from the file's mtime.
    """

    tenant_id: str
    generated_at: str
    tables: list[TableExport]


@dataclass(frozen=True)
class PurgeResult:
    """Per-table delete counts from :func:`purge_tenant`."""

    tenant_id: str
    deleted_per_table: dict[str, int]
    total_rows_deleted: int
    retained_per_table: dict[str, int]


def exportable_table_names() -> set[str]:
    """Every table the exporter can write to a manifest, from metadata alone."""
    return {
        t.name for t in SQLModel.metadata.tables.values() if "tenant_id" in t.columns
    } | _NON_SCOPED_TABLES_TO_INCLUDE


def _tenant_scoped_tables(session: Session) -> list[str]:
    """Return the names of every tenant-scoped table that **also
    exists in the connected database**.

    The intersection (metadata ∩ DB) matters for two reasons:

    1. A model registered via an import-time side effect that
       wasn't run by the conftest fixture would appear in
       :data:`SQLModel.metadata.tables` but not in the DB —
       export would 500. Test-environment hazard.
    2. A model whose alembic migration hasn't been applied to the
       target DB yet (deploys behind master) would also be in
       metadata-only — export would 500 in production. Skipping
       missing tables here keeps the export robust during a
       rolling deploy.

    Uses SQLAlchemy's Inspector against the live connection.
    Sorted alphabetically so export bundles diff cleanly.
    """
    inspector = inspect(session.connection())
    db_tables = set(inspector.get_table_names())
    return sorted(
        name
        for name in exportable_table_names() - _NON_SCOPED_TABLES_TO_INCLUDE
        if name in db_tables
    )


def _row_to_jsonable(row: Row, columns: list[str]) -> dict[str, Any]:
    """Convert a SQLAlchemy row to a JSON-safe dict.

    Handles the type coercions that the default JSON encoder
    chokes on:
    * ``datetime`` / ``date`` → ISO-8601 string
    * ``UUID`` → string
    * ``Decimal`` → string (preserves precision; consumers can
      re-parse if they need a numeric)
    * ``bytes`` → hex string with ``"0x"`` prefix (compact, and
      unambiguous if a row legitimately stores hex-string text)
    * dict / list → passed through (JSONB columns)
    * everything else → str() fallback so unknown types don't
      crash the export
    """
    result: dict[str, Any] = {}
    for col, value in zip(columns, row, strict=True):
        if value is None:
            result[col] = None
        elif isinstance(value, (datetime, date)):
            result[col] = value.isoformat()
        elif isinstance(value, uuid.UUID):
            result[col] = str(value)
        elif isinstance(value, Decimal):
            result[col] = str(value)
        elif isinstance(value, (bytes, bytearray)):
            result[col] = "0x" + bytes(value).hex()
        elif isinstance(value, (str, int, float, bool, dict, list)):
            result[col] = value
        else:
            result[col] = str(value)
    return result


def export_tenant_data(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    max_rows_per_table: int = _DEFAULT_MAX_ROWS_PER_TABLE,
) -> ExportBundle:
    """Build a full export of every tenant-scoped row.

    Includes the ``tenants`` row itself for self-description.
    Each table is capped at ``max_rows_per_table`` rows; the
    ``truncated`` flag on the per-table block indicates a cap hit.

    Caller owns the session. No commits.
    """
    table_exports: list[TableExport] = []
    scoped = _tenant_scoped_tables(session)

    # Tenants row first — consumers reading the bundle want the
    # tenant metadata before the per-table dumps for context.
    tenants_table = SQLModel.metadata.tables["tenants"]
    tenant_columns = [c.name for c in tenants_table.columns]
    tenant_stmt = select(tenants_table).where(tenants_table.c.id == tenant_id)
    tenant_rows = session.execute(tenant_stmt).all()
    table_exports.append(
        TableExport(
            table="tenants",
            row_count=len(tenant_rows),
            truncated=False,
            rows=[_row_to_jsonable(r, tenant_columns) for r in tenant_rows],
        )
    )

    for name in scoped:
        if name in _NON_SCOPED_TABLES_TO_INCLUDE:
            # Already exported above as the tenants row.
            continue
        table = SQLModel.metadata.tables[name]
        columns = [c.name for c in table.columns]
        # Order by primary key (id) when present so exports are
        # stable; fall back to no order for tables without an
        # ``id`` column (rare — composite-key tables).
        order_col = table.c.id if "id" in table.columns else None
        stmt = (
            select(table)
            .where(table.c.tenant_id == tenant_id)
            .limit(max_rows_per_table + 1)  # +1 to detect truncation
        )
        if order_col is not None:
            stmt = stmt.order_by(order_col)
        rows = session.execute(stmt).all()
        truncated = len(rows) > max_rows_per_table
        if truncated:
            rows = rows[:max_rows_per_table]
        table_exports.append(
            TableExport(
                table=name,
                row_count=len(rows),
                truncated=truncated,
                rows=[_row_to_jsonable(r, columns) for r in rows],
            )
        )
        if truncated:
            logger.warning(
                "Tenant %s export: table %r truncated at %d rows",
                tenant_id,
                name,
                max_rows_per_table,
            )

    return ExportBundle(
        tenant_id=str(tenant_id),
        # ``utcnow()`` matches the rest of the codebase + the
        # docstring's UTC guarantee. ``datetime.now().astimezone()``
        # would have produced local time, ambiguous to a tooling
        # consumer reading the bundle months later in a different
        # timezone. /security review.
        generated_at=utcnow().isoformat(),
        tables=table_exports,
    )


def build_tenant_zip_bytes(bundle: ExportBundle) -> bytes:
    """Serialize an export bundle as ZIP bytes.

    Single source of truth for the on-disk layout of a tenant
    export. Both the synchronous ``GET /export-archive`` endpoint
    and the encrypted-export runner go through here so the
    manifest schema can't drift between them.

    Layout:
      - ``manifest.json`` — generated_at + tenant_id + per-table
        row counts and truncation flags. Self-describing so the
        ZIP is interpretable without the API running.
      - ``<table>.json`` — one file per tenant-scoped table the
        bundle contains.
    """
    import io
    import json
    from zipfile import ZIP_DEFLATED, ZipFile

    buf = io.BytesIO()
    with ZipFile(buf, mode="w", compression=ZIP_DEFLATED) as zf:
        manifest = {
            "generated_at": bundle.generated_at,
            "tenant_id": bundle.tenant_id,
            "tables": [
                {"name": t.table, "rows": t.row_count, "truncated": t.truncated}
                for t in bundle.tables
            ],
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        for table_export in bundle.tables:
            zf.writestr(
                f"{table_export.table}.json",
                json.dumps(table_export.rows, indent=2),
            )
    return buf.getvalue()


def lock_purgeable_tenant(session: Session, tenant_id: uuid.UUID) -> Tenant:
    """The soft-deleted tenant, locked; raises when it is missing or not deleted."""
    tenant = session.exec(
        sql_select(Tenant).where(Tenant.id == tenant_id).with_for_update()
    ).first()
    if tenant is None:
        raise TenantNotPurgeableError(f"Tenant {tenant_id} not found")
    if tenant.status != "deleted":
        raise TenantNotPurgeableError(
            f"Tenant {tenant_id} status is {tenant.status!r}; "
            "must be 'deleted' before purge. Soft-delete first."
        )
    return tenant


def _tenant_row_counts(
    session: Session, tenant_id: uuid.UUID, project_ids: list[str]
) -> tuple[dict[str, int], dict[str, int]]:
    """Rows still keyed to the tenant, and rows it keeps, per table.

    Counted by the database across ``public`` and ``lodge_private``: tables
    with a ``tenant_id`` by tenant, tables with only a ``project_id`` by the
    tenant's projects (passed in, since a purge has already deleted them).
    """
    counts = session.execute(
        text("SELECT lodge_tenant_row_counts(:tenant, CAST(:projects AS uuid[]), :retained)"),
        {"tenant": tenant_id, "projects": project_ids, "retained": sorted(RETAINED_ON_PURGE)},
    ).scalar_one()
    return dict(counts["remaining"]), dict(counts["retained"])


def purge_tenant(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> PurgeResult:
    """Hard-delete every row the tenant owns and the tenant row itself.

    The database finds the rows (``lodge_purge_tenant_rows``, migration 0954):
    every table in ``public`` and ``lodge_private`` keyed by the tenant or one
    of its projects, and every table that depends on those through a foreign
    key, deleted in foreign-key order. Tables in :data:`RETAINED_ON_PURGE`
    keep their rows. Afterwards it counts again and raises
    :class:`TenantPurgeIncompleteError` if any row is left, which rolls the
    whole purge back.

    Requires the tenant to be soft-deleted first (``status='deleted'``) and
    its purge claimed (``Tenant.purge_claimed_at``, set by
    ``organization_purge``); the database refuses otherwise. The caller owns
    the session and commits.

    The ``tenant.purged`` audit event carries ``tenant_id=None``: it is a
    system-level record of the action and must outlive the tenant it names.
    """
    tenant = lock_purgeable_tenant(session, tenant_id)
    slug, name = tenant.slug, tenant.name
    walked = session.execute(
        text("SELECT lodge_purge_tenant_rows(:tenant, :retained)"),
        {"tenant": tenant_id, "retained": sorted(RETAINED_ON_PURGE)},
    ).scalar_one()
    deleted: dict[str, int] = dict(walked["deleted"])
    project_ids: list[str] = list(walked["projects"])
    # The walk deleted the tenant row; the session must not write it back.
    session.expunge(tenant)

    remaining, retained = _tenant_row_counts(session, tenant_id, project_ids)
    if remaining:
        raise TenantPurgeIncompleteError(tenant_id, remaining)

    audit_event = publish_and_persist(
        session,
        build_domain_event(
            verb=TENANT_PURGED_VERB,
            actor_id=actor_id,
            tenant_id=None,
            payload={
                "tenant_id": str(tenant_id),
                "tenant_slug": slug,
                "tenant_name": name,
                "deleted_per_table": deleted,
                "retained_per_table": retained,
            },
        ),
    )
    # Pinned so a session listener that stamps tenant_id from the context can
    # never scope the record of a purge to the tenant it removed.
    assert audit_event.tenant_id is None, (
        f"tenant.purged audit event must carry tenant_id=None; got {audit_event.tenant_id}"
    )
    return PurgeResult(
        tenant_id=str(tenant_id),
        deleted_per_table=deleted,
        total_rows_deleted=sum(deleted.values()),
        retained_per_table=retained,
    )


__all__ = [
    "build_tenant_zip_bytes",
    "ExportBundle",
    "PurgeResult",
    "RETAINED_ON_PURGE",
    "TENANT_PURGED_VERB",
    "TableExport",
    "TenantLifecycleError",
    "TenantNotPurgeableError",
    "TenantPurgeIncompleteError",
    "export_tenant_data",
    "lock_purgeable_tenant",
    "purge_tenant",
]
