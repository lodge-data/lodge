"""Run a tracked WAL-G base-backup from the host cron.

The HTTP trigger endpoint at ``POST /admin/dr/walg/base-backups`` is
fine for small clusters but a base-backup of a multi-hundred-GB
database can run longer than a typical LB idle timeout. This entry
point lets operators schedule the same tracked base-backup from a
host-side cron without going through HTTP at all.

Recommended cron (as the deploy user, daily at 02:00 UTC):

    0 2 * * * cd /opt/lodge && docker compose exec -T api \
      python -m backend.scripts.ops.walg_base_backup \
      >> /var/log/lodge-walg.log 2>&1

The wrapper inserts a ``walg_base_backups`` row, runs ``wal-g
backup-push``, and finalizes the row. The exit code mirrors the
underlying run so cron's failure-mail covers the unhappy path.

Exit codes:
    0 — base-backup completed successfully
    1 — wal-g binary missing or wal-g exited non-zero
    2 — another run is already in 'running' status
"""

from __future__ import annotations

import logging
import sys
from typing import Optional

from sqlmodel import Session, create_engine

import backend.core.ops.wal_g as wal_g
from backend.config import settings
from backend.models.operations.walg_base_backups import SOURCE_SCHEDULED

logger = logging.getLogger("walg_base_backup")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    # We open our own engine + session here rather than reuse the
    # api app factory — this script is meant to run inside the api
    # container but stays decoupled from the FastAPI lifecycle so it
    # can also run as a one-shot ``python -m`` invocation against an
    # idle deployment.
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    with Session(engine) as session:
        if wal_g.has_running_backup(session):
            logger.error(
                "another wal-g base-backup is already 'running'; refusing "
                "to start. Clear the stuck row via "
                "DELETE /admin/dr/walg/base-backups/running first."
            )
            return 2

        run_id, result = wal_g.push_base_backup(
            session,
            actor_user_id=None,  # host cron has no user identity
            source=SOURCE_SCHEDULED,
            pgdata_path=settings.walg_pgdata_path,
        )

    if result.success:
        logger.info(
            "wal-g base-backup completed: run_id=%s name=%s size=%s duration=%.1fs",
            run_id,
            result.backup_name,
            result.size_bytes,
            result.duration_seconds,
        )
        return 0

    err: Optional[str] = result.error
    logger.error(
        "wal-g base-backup failed: run_id=%s duration=%.1fs error=%s",
        run_id,
        result.duration_seconds,
        err,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
