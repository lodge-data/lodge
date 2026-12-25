"""Point-in-time-recovery (PITR) readiness detection.

The built-in ``backup.py`` ships ``pg_dump`` snapshots — those let an
operator restore to the moment the dump was taken. PITR is a strictly
larger guarantee: continuous WAL archiving lets you restore to any
second between two snapshots. Lodge does not configure WAL archiving
itself; it is an operator-side concern (see ``docs/operations/operating.md``).

This module is the *detector*. It introspects the running Postgres
cluster + the API container's environment and reports per-gate status
so the admin DR readiness page can tell an operator exactly which
PITR precondition is missing. It does not reconfigure anything.

Gates evaluated:

1. ``wal_level``           — must be ``replica`` or ``logical`` (not
                              ``minimal``). Without it, archived WAL
                              cannot drive a recovery.
2. ``archive_mode``        — must be ``on`` (or ``always``). With
                              ``off`` the cluster never produces WAL
                              segments to archive.
3. ``archive_command``     — non-empty. PG15+ also accepts
                              ``archive_library`` set, in which case
                              the command may be empty.
4. ``max_wal_senders``     — at least 1, so basebackup-style PITR
                              tooling (WAL-G, pgBackRest) can attach.
5. ``pg_stat_archiver``    — most recent archive succeeded; warn if
                              the most recent attempt failed or no WAL
                              has been archived in 2× ``archive_timeout``.
6. ``archive_destination`` — env-side: detect WAL-G / WAL-E /
                              pgBackRest configuration so the operator
                              can see *where* WAL is supposed to land.
                              Informational unless none is set.
7. ``archive_retention``   — for S3 WAL-G archives, verify lifecycle
                              expiration covers the archive prefix so
                              WAL storage cannot grow without bound.

Each gate has a status of ``ok`` / ``warning`` / ``failed``. The
overall ``ready`` flag is true only when no gate is ``failed`` —
warnings (e.g. archiver hasn't run yet on a cold cluster) don't
block PITR readiness because they may resolve on their own once the
operator runs ``CHECKPOINT`` or waits an ``archive_timeout`` window.

The detection is read-only: every call hits ``pg_settings`` /
``pg_stat_archiver`` views with a ``SELECT``. It runs in a few ms
on a healthy cluster and is safe to call from the admin UI on every
page render.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ops.pitr.archive_retention import evaluate_archive_retention

# Status constants — three states so we can distinguish "PITR cannot
# possibly work" (failed) from "PITR is likely fine but the archiver
# hasn't run yet on this fresh cluster" (warning).
STATUS_OK = "ok"
STATUS_WARNING = "warning"
STATUS_FAILED = "failed"

# Recognised WAL archive destination env vars. WAL-G accepts any
# *one* of the cloud-prefix vars; pgBackRest uses its own family. We
# don't validate credentials here — credentials would require an
# active probe round-trip and can fail for transient reasons. The
# detector reports *configuration*, not *connectivity*. (The runner
# integration that does live pushes is handled separately.)
_WALG_PREFIX_VARS: tuple[str, ...] = (
    "WALG_S3_PREFIX",
    "WALG_GS_PREFIX",
    "WALG_AZURE_PREFIX",
    "WALG_SWIFT_PREFIX",
    "WALG_FILE_PREFIX",
    "WALE_S3_PREFIX",  # Legacy WAL-E; some images still set this.
)
_PGBACKREST_VARS: tuple[str, ...] = (
    "PGBACKREST_REPO1_PATH",
    "PGBACKREST_REPO1_S3_BUCKET",
    "PGBACKREST_REPO1_GCS_BUCKET",
    "PGBACKREST_REPO1_AZURE_CONTAINER",
)


@dataclass(frozen=True)
class Gate:
    """Single readiness gate. ``value`` is the observed value (rendered
    for display); ``message`` is human-readable guidance. ``status``
    drives the overall ``ready`` rollup."""

    name: str
    status: str
    value: Optional[str]
    message: str


@dataclass(frozen=True)
class PitrReadiness:
    ready: bool
    checked_at: datetime
    postgres_version: Optional[str]
    archive_destination: Optional[str]  # e.g. "walg:s3", "pgbackrest", None
    gates: list[Gate]


_PG_SETTINGS_OF_INTEREST: tuple[str, ...] = (
    "wal_level",
    "archive_mode",
    "archive_command",
    "archive_library",
    "max_wal_senders",
    "archive_timeout",
)


def _query_pg_settings(session: Session) -> dict[str, str]:
    """Read every PITR-relevant ``pg_settings`` row in a single round
    trip. Returns ``{name: setting}``. Settings absent from the cluster
    (e.g. ``archive_library`` on PG <15) are simply missing from the
    returned dict — callers must use ``.get(name)``.
    """
    rows = session.execute(
        text("SELECT name, setting FROM pg_settings WHERE name = ANY(:names)"),
        {"names": list(_PG_SETTINGS_OF_INTEREST)},
    ).all()
    return {name: setting for name, setting in rows}


@dataclass(frozen=True)
class _ArchiverStats:
    archived_count: int
    last_archived_time: Optional[datetime]
    failed_count: int
    last_failed_time: Optional[datetime]


def _query_pg_stat_archiver(session: Session) -> Optional[_ArchiverStats]:
    """Read ``pg_stat_archiver`` once. Returns None on failure (e.g. the
    view not existing on a forked Postgres) so callers can treat it as
    "no data yet" instead of a hard error."""
    try:
        row = session.execute(
            text(
                """
                SELECT archived_count, last_archived_time,
                       failed_count, last_failed_time
                FROM pg_stat_archiver
                """
            )
        ).first()
    except Exception:  # noqa: BLE001 — defensive on hardened cluster
        return None
    if row is None:
        return None
    return _ArchiverStats(
        archived_count=int(row[0] or 0),
        last_archived_time=row[1],
        failed_count=int(row[2] or 0),
        last_failed_time=row[3],
    )


def _detect_archive_destination() -> Optional[str]:
    """Identify which WAL shipping tool is configured via env vars.

    Priority is explicit: WAL-G first (the docs recommend it), then
    pgBackRest. Returns a short identifier (``"walg:s3"``,
    ``"pgbackrest"``, ...) or None when nothing is configured.

    Detection is by env-var presence, not value contents — sniffing
    bucket names would tell us nothing about reachability and might
    log secrets via incidental error messages.
    """
    for var in _WALG_PREFIX_VARS:
        if not os.environ.get(var):
            continue
        # Family prefix tells us which tool is configured; strip it
        # before deriving the cloud-backend scheme so the label is
        # accurate (the legacy WAL-E vars surface as "wale:..." not
        # "walg:..." even though both share this list).
        if var.startswith("WALG_"):
            family, rest = "walg", var.removeprefix("WALG_")
        else:
            family, rest = "wale", var.removeprefix("WALE_")
        scheme = rest.lower().removesuffix("_prefix") or "configured"
        return f"{family}:{scheme}"
    for var in _PGBACKREST_VARS:
        if os.environ.get(var):
            return "pgbackrest"
    return None


def _wal_level_gate(value: Optional[str]) -> Gate:
    if value is None:
        return Gate(
            name="wal_level",
            status=STATUS_FAILED,
            value=None,
            message="Could not read wal_level from pg_settings.",
        )
    if value in ("replica", "logical"):
        return Gate(
            name="wal_level",
            status=STATUS_OK,
            value=value,
            message=f"wal_level={value} is sufficient for PITR.",
        )
    return Gate(
        name="wal_level",
        status=STATUS_FAILED,
        value=value,
        message=(
            f"wal_level={value!r} cannot drive PITR. "
            "Set wal_level=replica (or logical) in postgresql.conf "
            "and restart the cluster."
        ),
    )


def _archive_mode_gate(value: Optional[str]) -> Gate:
    if value in ("on", "always"):
        return Gate(
            name="archive_mode",
            status=STATUS_OK,
            value=value,
            message=f"archive_mode={value}; the cluster will produce WAL segments.",
        )
    return Gate(
        name="archive_mode",
        status=STATUS_FAILED,
        value=value,
        message=(
            f"archive_mode={value!r}. "
            "Set archive_mode=on in postgresql.conf and restart "
            "(this setting requires a full restart, not a reload)."
        ),
    )


def _archive_command_gate(archive_command: Optional[str], archive_library: Optional[str]) -> Gate:
    """Evaluate archive_command / archive_library presence.

    The raw ``archive_command`` is intentionally NOT returned in
    ``Gate.value``: operators frequently inline shell snippets that
    contain credentials (`aws s3 cp ... --profile ...`,
    pgBackRest passphrases, hand-pasted secrets), and this endpoint
    is the kind of thing an operator screen-shares during an
    incident. ``Gate.value`` reports a redacted boolean-shaped
    indicator instead so the readiness page has signal without the
    leak surface.
    """
    has_command = bool(archive_command and archive_command not in ("", "(disabled)"))
    has_library = bool(archive_library)
    if has_command:
        return Gate(
            name="archive_command",
            status=STATUS_OK,
            value="<set>",
            message="archive_command is set; WAL segments will be shipped.",
        )
    if has_library:
        return Gate(
            name="archive_command",
            status=STATUS_OK,
            value=f"archive_library:{archive_library}",
            message=(
                "archive_library is set (PG15+ replacement for "
                "archive_command); WAL segments will be shipped."
            ),
        )
    return Gate(
        name="archive_command",
        status=STATUS_FAILED,
        value="<empty>",
        message=(
            "archive_command is empty/disabled and archive_library is unset. "
            'Configure one of them (e.g. "wal-g wal-push %p") so the '
            "archiver has somewhere to send WAL segments."
        ),
    )


def _max_wal_senders_gate(value: Optional[str]) -> Gate:
    try:
        n = int(value) if value is not None else 0
    except (TypeError, ValueError):
        n = 0
    if n >= 1:
        return Gate(
            name="max_wal_senders",
            status=STATUS_OK,
            value=str(n),
            message=f"max_wal_senders={n}; basebackup tooling can attach.",
        )
    return Gate(
        name="max_wal_senders",
        status=STATUS_FAILED,
        value=str(n),
        message=(
            f"max_wal_senders={n}. WAL-G / pgBackRest base-backup probes need "
            "at least 1 (recommend 3-5). Bump this in postgresql.conf and "
            "restart."
        ),
    )


def _archiver_stats_gate(
    stats: Optional[_ArchiverStats], archive_timeout_s: int, now: datetime
) -> Gate:
    """Evaluate the freshness of the most recent archive attempt.

    Cold cluster (archived_count == 0 and no failures) → warning, not
    failure: the operator may have just turned on archiving and is
    waiting on the first segment switch. Once the first WAL ships,
    subsequent runs of this check will resolve to ``ok``.
    """
    if stats is None:
        return Gate(
            name="pg_stat_archiver",
            status=STATUS_WARNING,
            value=None,
            message="pg_stat_archiver view is unavailable on this cluster.",
        )
    archived = stats.archived_count
    failed = stats.failed_count
    last_archived = stats.last_archived_time
    last_failed = stats.last_failed_time

    if archived == 0 and failed == 0:
        return Gate(
            name="pg_stat_archiver",
            status=STATUS_WARNING,
            value="no activity",
            message=(
                "Archiver has not run yet. Wait for the first archive_timeout "
                "tick or run CHECKPOINT to force a segment switch."
            ),
        )

    # Most recent attempt failed: archived succeeded *before* the last
    # failure. This is the headline failure mode (bucket auth broke,
    # disk full on the archive volume) — ship as failed.
    if last_failed is not None and (last_archived is None or last_failed > last_archived):
        return Gate(
            name="pg_stat_archiver",
            status=STATUS_FAILED,
            value=f"failed_count={failed}",
            message=(
                f"Most recent WAL push failed at "
                f"{last_failed.isoformat() if last_failed else '?'}. "
                "Inspect Postgres logs and verify archive credentials/path."
            ),
        )

    # Stale-archive check: an idle cluster will go > archive_timeout
    # between segment switches because nothing is writing. We allow 2x
    # archive_timeout as a soft band, capped at 1 hour minimum so cold
    # clusters don't flap. archive_timeout=0 means "switch only when a
    # segment fills" — skip the staleness check entirely in that case.
    if archive_timeout_s > 0 and last_archived is not None:
        # Coerce naive timestamps from Postgres to UTC for the delta.
        if last_archived.tzinfo is None:
            last_archived = last_archived.replace(tzinfo=timezone.utc)
        budget = max(2 * archive_timeout_s, 3600)
        age_s = (now - last_archived).total_seconds()
        if age_s > budget:
            return Gate(
                name="pg_stat_archiver",
                status=STATUS_WARNING,
                value=last_archived.isoformat(),
                message=(
                    f"Last successful archive was {int(age_s)}s ago "
                    f"(>{budget}s budget). Either the cluster is idle "
                    "or the archiver has stalled silently."
                ),
            )

    iso = last_archived.isoformat() if last_archived else "unknown"
    return Gate(
        name="pg_stat_archiver",
        status=STATUS_OK,
        value=iso,
        message=(f"{archived} WAL segments archived, {failed} failed; last success {iso}."),
    )


def _archive_destination_gate(destination: Optional[str]) -> Gate:
    if destination is None:
        return Gate(
            name="archive_destination",
            status=STATUS_WARNING,
            value=None,
            message=(
                "No WAL-G / pgBackRest destination env vars detected in the "
                "API container. The Postgres server may still have an "
                "archive_command pointing at a file path; if so, this is "
                "advisory only. See docs/operations/operating.md for the recommended "
                "WAL-G setup."
            ),
        )
    return Gate(
        name="archive_destination",
        status=STATUS_OK,
        value=destination,
        message=f"WAL archive destination configured: {destination}.",
    )


def _archive_retention_gate() -> Gate:
    probe = evaluate_archive_retention()
    return Gate(
        name="archive_retention",
        status=probe.status,
        value=probe.value,
        message=probe.message,
    )


def evaluate_pitr_readiness(session: Session) -> PitrReadiness:
    """Run every gate in one pass and roll up to a single ``ready`` flag."""
    now = datetime.now(timezone.utc)

    version_row = session.execute(text("SELECT version()")).first()
    pg_version = version_row[0] if version_row else None

    settings = _query_pg_settings(session)
    try:
        archive_timeout_s = int(settings.get("archive_timeout") or 0)
    except ValueError:
        archive_timeout_s = 0

    stats = _query_pg_stat_archiver(session)
    destination = _detect_archive_destination()

    gates = [
        _wal_level_gate(settings.get("wal_level")),
        _archive_mode_gate(settings.get("archive_mode")),
        _archive_command_gate(settings.get("archive_command"), settings.get("archive_library")),
        _max_wal_senders_gate(settings.get("max_wal_senders")),
        _archiver_stats_gate(stats, archive_timeout_s, now),
        _archive_destination_gate(destination),
        _archive_retention_gate(),
    ]

    ready = all(g.status != STATUS_FAILED for g in gates)
    return PitrReadiness(
        ready=ready,
        checked_at=now,
        postgres_version=pg_version,
        archive_destination=destination,
        gates=gates,
    )


__all__ = [
    "Gate",
    "PitrReadiness",
    "STATUS_FAILED",
    "STATUS_OK",
    "STATUS_WARNING",
    "evaluate_pitr_readiness",
]
