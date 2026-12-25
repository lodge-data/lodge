"""PITR restore-drill verification + tracking.

The roadmap calls for a "PITR restore drill command that restores
into an isolated database and verifies migrations." Restoring into
an isolated database is operator-environment-specific (which docker
network, which image carries wal-g, which credentials drive the
fetch) and lives in a host-side bash template the operator
customizes. Lodge's contribution is the *verification* — given a
database URL pointing at the restored cluster, run the same
post-restore checks ``scripts/dr/dr-verify.sh`` runs after a real
emergency restore, plus an alembic-coherence check, and record the
outcome in ``pitr_restore_drills`` for the L04 dashboard to render.

Why this split:

- A restore drill that succeeds in script but never reports back is
  a drill no one trusts. Centralizing the result lets operators
  answer "when was the last successful drill?" with one query.
- A drill that *fails* needs structured detail (which check failed,
  what error_text). Free-form bash logs don't surface that on a
  dashboard.
- The verify queries themselves are stable across deployments — the
  Lodge schema is the same in every install. So while the restore
  step lives in operator territory, the check step is pure
  Lodge-territory and ships with us.

Verification mirrors the five gates from ``scripts/dr/dr-verify.sh``:

1. ``alembic_version`` table has exactly one row holding a
   well-formed migration revision.
2. ``users`` / ``projects`` / ``documents`` tables exist + are
   queryable.
3. At least one ``users`` row exists (a base backup with no users
   is structurally broken).
4. ``pg_proc`` is readable (catalog integrity check; corrupt
   pg_restore can leave pg_proc broken).
5. The observed alembic head matches the *current* head from
   ``backend.migrations.env`` — a drill that succeeds against an
   ancient base backup but at a stale revision is a drill that
   masks a real PITR problem (the base backup may predate a
   migration the production cluster has already applied).
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from sqlalchemy import Connection, create_engine, text

from backend.core.ops._text_redact import redact_text
from backend.core.ops.pitr_drill.records import (
    cancel_drill,
    claim_queued_drill,
    list_drills,
    record_drill_finish,
    record_drill_progress,
    record_drill_start,
)
from backend.core.ops.pitr_drill.types import VerifyCheck, VerifyResult
from backend.models.operations.pitr_restore_drills import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    PitrRestoreDrill,
)

logger = logging.getLogger(__name__)


# Pinned to match dr-verify.sh's regex. Lodge names its revisions
# (``0978_entity_name_candidates``) and alembic stores at most 32
# characters. A database whose revision doesn't match this shape is
# structurally suspect.
_ALEMBIC_REV_RE = re.compile(r"^[0-9a-z_]{4,32}$")


def _check_alembic_version(conn: Connection) -> VerifyCheck:
    """Confirm exactly one row in ``alembic_version`` and the value
    has the shape of a migration revision."""
    try:
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).all()
    except Exception as exc:  # noqa: BLE001 — narrow drivers raise too
        return VerifyCheck(
            name="alembic_version_table",
            passed=False,
            detail=redact_text(f"could not query alembic_version: {exc}"),
        )

    if len(rows) == 0:
        return VerifyCheck(
            name="alembic_version_table",
            passed=False,
            detail="alembic_version table is empty",
        )
    if len(rows) > 1:
        return VerifyCheck(
            name="alembic_version_table",
            passed=False,
            detail=f"expected 1 row, got {len(rows)}",
        )

    revision = (rows[0][0] or "").strip()
    if not _ALEMBIC_REV_RE.match(revision):
        return VerifyCheck(
            name="alembic_version_table",
            passed=False,
            detail=(
                f"revision {revision!r} is not a migration revision "
                "(4-32 lowercase letters, digits and underscores)"
            ),
        )
    return VerifyCheck(
        name="alembic_version_table",
        passed=True,
        detail=revision,
    )


# Pinned table list for the core-tables / row-count checks. A drill
# that finds any of these unreadable indicates a structurally broken
# restore. The same list drives the count-collection step so we
# avoid a second round of queries for the same tables.
_CORE_TABLES: tuple[str, ...] = ("users", "projects", "documents")


def _table_count(conn: Connection, table: str) -> Optional[int]:
    """``count(*)`` on a single table. None on read failure (e.g.
    table missing). Used both as the existence probe and the value
    source for the per-table sanity counters — one query, two
    signals."""
    try:
        row = conn.execute(text(f"SELECT count(*) FROM {table}")).first()
        return int(row[0]) if row else None
    except Exception:  # noqa: BLE001
        return None


def _check_pg_catalog(conn: Connection) -> VerifyCheck:
    """A corrupt pg_restore leaves ``pg_proc`` broken; this is the
    fastest sanity test for catalog integrity."""
    try:
        conn.execute(text("SELECT proname FROM pg_proc LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        return VerifyCheck(
            name="pg_catalog",
            passed=False,
            detail=redact_text(f"pg_proc unreadable: {exc}"),
        )
    return VerifyCheck(name="pg_catalog", passed=True)


def _expected_alembic_head() -> Optional[str]:
    """Read the head revision of the packaged migrations so we can
    compare it to what the drilled DB reports. Returns None if the
    head can't be resolved (operator running the drill from an
    incomplete checkout); we treat that as a soft warning rather
    than a failure."""
    try:
        from backend.migrations.release import release_head

        return release_head()
    except Exception:  # noqa: BLE001 — env-dependent, never fatal
        return None


def _check_alembic_head_matches(observed: Optional[str]) -> VerifyCheck:
    """Compare the observed revision to the local alembic head. A
    mismatch means the drill restored an *old* base backup whose
    revision is stale relative to current production — the drill
    isn't a fair PITR test in that case."""
    if observed is None:
        return VerifyCheck(
            name="alembic_head_match",
            passed=False,
            detail="no observed revision to compare",
        )
    expected = _expected_alembic_head()
    if expected is None:
        # The packaged migrations aren't readable here. This
        # is a soft pass — we still record what the drilled DB
        # reported so operators can compare manually.
        return VerifyCheck(
            name="alembic_head_match",
            passed=True,
            detail=f"local head not resolvable; observed {observed}",
        )
    if observed == expected:
        return VerifyCheck(
            name="alembic_head_match",
            passed=True,
            detail=f"matches local head {expected}",
        )
    return VerifyCheck(
        name="alembic_head_match",
        passed=False,
        detail=f"observed {observed} != local head {expected}",
    )


def verify_restored_database(target_db_url: str) -> VerifyResult:
    """Run every verification check against the restored cluster.

    Connects to ``target_db_url`` (a fresh Postgres URL pointing at
    the isolated drill instance), runs the gates over a single
    shared connection, and returns a structured result. Never
    raises — connection failures and per-check errors are captured
    in the result.
    """
    result = VerifyResult()
    try:
        engine = create_engine(
            target_db_url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 10},
        )
    except Exception as exc:  # noqa: BLE001
        result.error = redact_text(f"could not create engine for target URL: {exc}")
        return result

    try:
        try:
            conn_ctx = engine.connect()
        except Exception as exc:  # noqa: BLE001
            # Connection-level failure: emit one synthetic failed
            # check so the dashboard has something concrete to show
            # instead of an opaque empty drill row.
            result.error = redact_text(f"could not connect: {exc}")
            result.checks.append(
                VerifyCheck(
                    name="connect",
                    passed=False,
                    detail=result.error,
                )
            )
            return result

        with conn_ctx as conn:
            ver_check = _check_alembic_version(conn)
            result.checks.append(ver_check)
            if ver_check.passed:
                result.alembic_revision = ver_check.detail

            result.checks.append(_check_alembic_head_matches(result.alembic_revision))

            # Table existence + sanity counts in one pass per table:
            # a None count means "could not read", which is also the
            # core_tables-level failure signal.
            counts: dict[str, Optional[int]] = {t: _table_count(conn, t) for t in _CORE_TABLES}
            result.user_count = counts.get("users")
            result.project_count = counts.get("projects")
            result.document_count = counts.get("documents")

            missing = [t for t, c in counts.items() if c is None]
            if missing:
                result.checks.append(
                    VerifyCheck(
                        name="core_tables",
                        passed=False,
                        detail=f"unreadable tables: {', '.join(missing)}",
                    )
                )
            else:
                result.checks.append(
                    VerifyCheck(
                        name="core_tables",
                        passed=True,
                        detail=", ".join(_CORE_TABLES),
                    )
                )

            result.checks.append(
                VerifyCheck(
                    name="users_nonempty",
                    passed=(result.user_count or 0) >= 1,
                    detail=f"observed {result.user_count} rows",
                )
            )

            result.checks.append(_check_pg_catalog(conn))
    finally:
        engine.dispose()

    result.passed = all(c.passed for c in result.checks)
    return result


__all__ = [
    "STATUS_CANCELLED",
    "STATUS_FAILURE",
    "STATUS_QUEUED",
    "STATUS_RUNNING",
    "STATUS_SUCCESS",
    "SOURCE_MANUAL",
    "SOURCE_SCHEDULED",
    "PitrRestoreDrill",
    "VerifyCheck",
    "VerifyResult",
    "cancel_drill",
    "claim_queued_drill",
    "list_drills",
    "record_drill_finish",
    "record_drill_progress",
    "record_drill_start",
    "verify_restored_database",
]
