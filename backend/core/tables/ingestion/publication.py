"""Record table materialization and version evidence."""

import logging
import random
import time
import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.core.db.lock_contention import is_lock_contention
from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)


def _record_datatable_materialization(
    session: Session,
    dt: DataTable,
    *,
    label: str,
    connector_config_id: Optional[uuid.UUID] = None,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    transactional: bool = False,
) -> None:
    """Best-effort DataTable materialization checkpoint, isolated in a SAVEPOINT.

    Transform outputs already emit one of these (see
    ``backend.core.transforms.lineage.emitters``), but ingested tables did
    not, so a DataTable born from an upload or a connector sync had no
    materialization at all. Anything downstream that binds itself to the
    source snapshot it read -- ``start_tabular_materialization_projection``
    looks one up to fill ``source_materialization_id``, which the
    ``asset_boundary`` projection proof then requires -- had nothing to bind
    to, so that proof failed for every projection off an ingested table.

    The producer identity is carried through rather than flattened: a
    connector sync's checkpoint should not be indistinguishable from a
    manual upload's, which is the fork the canonical payload builder in
    ``backend.modules.lineage.materialization_contract`` exists to prevent.

    Failure here must not roll back the ingest: the rows are already
    durable, and a missing lineage event is not worth losing them over.
    """
    try:
        from backend.modules.assets import AssetKind
        from backend.modules.lineage import record_materialization
        from backend.modules.lineage.materialization_contract import (
            build_materialization_event_payload,
        )

        with session.begin_nested():
            record_materialization(
                session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=dt.id,
                run_id=None,
                metadata=build_materialization_event_payload(
                    base={"label": label, "row_count": dt.row_count},
                    producer_kind="connector_sync"
                    if connector_config_id is not None
                    else "ingestion_pipeline",
                    producer_id=connector_config_id,
                    materialization_role="ingest_output",
                    target_asset_kind=AssetKind.DATATABLE,
                    target_asset_id=dt.id,
                    target_mode="commit_existing",
                    transaction_id=dt.live_transaction_id,
                    downstream_policy=downstream_policy,
                    materialization_context=materialization_context,
                ),
                tenant_id=dt.tenant_id,
                project_id=dt.project_id,
            )
        if transactional:
            session.flush()
        else:
            session.commit()
    except Exception:  # noqa: BLE001
        if transactional:
            raise
        logger.exception("failed to record materialization for datatable=%s", dt.id)


#: Contention clears when the competing transaction ends; PostgreSQL's
#: deadlock_timeout already spaces a deadlock victim's retries.
_SNAPSHOT_ATTEMPTS = 4


def _record_version_snapshot(
    session: Session, dt: DataTable, *, label: str, transactional: bool = False
) -> None:
    """Record the AssetVersion snapshot, retrying lock contention.

    Any other failure, or contention on the last attempt, raises: a table
    missing its version history must not report a successful write. Callers
    commit the table first, so a rollback here undoes only the snapshot and
    releases its locks before the retry waits.
    """
    from backend.modules.versions import snapshot_datatable

    datatable_id = dt.id
    if transactional:
        snapshot_datatable(session, datatable_id, label=label)
        session.flush()
        return
    for attempt in range(1, _SNAPSHOT_ATTEMPTS + 1):
        try:
            snapshot_datatable(session, datatable_id, label=label)
            session.commit()
            return
        except Exception as exc:
            session.rollback()
            if attempt == _SNAPSHOT_ATTEMPTS or not is_lock_contention(exc):
                raise
            logger.warning(
                "asset_version snapshot for datatable=%s hit lock contention; retry %d of %d",
                datatable_id,
                attempt,
                _SNAPSHOT_ATTEMPTS - 1,
            )
            time.sleep(random.uniform(0.05, 0.2) * attempt)
