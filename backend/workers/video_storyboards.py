"""The worker that builds a video file's scrub storyboard.

Queued by the first storyboard request for a file blob (``backend/api/files/
storyboard.py``), which is also how files uploaded before storyboards existed
get one. On the ``background`` queue: the general worker Jobs consume it in
every deployment (``scripts/deploy/containerapp_worker_topology.py``), and decoding
needs no host-local resource.

The video is read once, front to back, through a buffered range reader over
the stored object; the sheets are packed into a spooled temporary file and
uploaded as one object. ``max_retries=0`` because a retry belongs to the next
viewer request (``store.request_storyboard``), which waits out a failed or
abandoned generation before trying again.
"""

from __future__ import annotations

import logging
import uuid
from tempfile import SpooledTemporaryFile

import dramatiq

import backend.workers.runtime as runtime
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.namespace import assert_main_branch_external_mutation
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.object_storage.transaction_writes import track_transaction_writes
from backend.modules.video_storyboards.generate import StoryboardUnavailable, generate_storyboard
from backend.modules.video_storyboards.source_stream import RangeReaderStream
from backend.modules.video_storyboards.store import (
    StaleGeneration,
    claim_generation,
    complete_generation,
    fail_generation,
    storyboard_key,
)

logger = logging.getLogger(__name__)

#: Packed sheets stay in memory up to this size, then spill to disk.
SPOOL_MEMORY_BYTES = 16 * 1024 * 1024


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=2_700_000)  # 45 minutes
def generate_video_storyboard(storyboard_id: str, generation_token: str) -> None:
    """Build and publish one storyboard generation, or record why it failed.

    Storyboards are unbranched rows keyed by their file, so the work runs in
    Main whatever branch the request came from.
    """
    with selected_branch_scope(None):
        _run(uuid.UUID(storyboard_id), uuid.UUID(generation_token))


def _run(storyboard_id: uuid.UUID, token: uuid.UUID) -> None:
    with runtime.get_session() as session:
        row = claim_generation(session, storyboard_id, token)
        if row is None:
            session.rollback()
            logger.info("Storyboard %s generation was superseded before it ran", storyboard_id)
            return
        session.commit()
        tenant_id, project_id = row.tenant_id, row.project_id
        file_id, source_key = row.file_id, row.source_key
    key = storyboard_key(project_id, file_id, source_key, token)
    try:
        with project_storage_scope(tenant_id, project_id):
            superseded = _build_and_publish(storyboard_id, token, source_key, key)
            _delete_superseded(storyboard_id, superseded)
    except StaleGeneration:
        # The rolled-back publish already removed this generation's blob.
        logger.info("Storyboard %s was requeued while generating; output discarded", storyboard_id)
    except StoryboardUnavailable as exc:
        logger.warning("Storyboard %s cannot be generated: %s", storyboard_id, exc)
        _record_failure(storyboard_id, token, permanent=True)
    except BaseException:
        logger.exception("Storyboard %s generation failed", storyboard_id)
        _record_failure(storyboard_id, token, permanent=False)
        raise


def _build_and_publish(
    storyboard_id: uuid.UUID, token: uuid.UUID, source_key: str, key: str
) -> list[str]:
    storage = get_object_storage()
    with SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES, mode="w+b") as packed:
        manifest = generate_storyboard(RangeReaderStream(storage.range_reader(source_key)), packed)
        packed.seek(0)
        with runtime.get_session() as session:
            session.connection()  # Establish the transaction before tracking its write.
            # A failed or refused publish rolls back and deletes the blob.
            track_transaction_writes(session, [key])
            storage.put(key, packed, content_type="application/octet-stream")
            superseded = complete_generation(
                session, storyboard_id, token, blob_key=key, manifest=manifest
            )
            session.commit()
    return superseded


def _delete_superseded(storyboard_id: uuid.UUID, keys: list[str]) -> None:
    """Remove the storyboards of the file's earlier blobs, now that the new one is live.

    Every key named a storyboard row of the same file that the publish deleted,
    so nothing references it any more. A failed delete leaves an unreferenced
    object and is logged; the published storyboard is unaffected.
    """
    if not keys:
        return
    assert_main_branch_external_mutation("superseded storyboard cleanup")
    storage = get_object_storage()
    for key in keys:
        try:
            storage.delete(key)
        except Exception:
            logger.exception(
                "Storyboard %s could not delete superseded blob %s", storyboard_id, key
            )


def _record_failure(storyboard_id: uuid.UUID, token: uuid.UUID, *, permanent: bool) -> None:
    try:
        with runtime.get_session() as session:
            fail_generation(session, storyboard_id, token, permanent=permanent)
            session.commit()
    except Exception:
        logger.exception("Storyboard %s failure could not be recorded", storyboard_id)


__all__ = ["generate_video_storyboard"]
