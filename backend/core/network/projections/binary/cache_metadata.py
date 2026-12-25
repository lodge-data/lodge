"""Shared durable metadata and blob lifecycle helpers for binary caches."""

from __future__ import annotations

from typing import IO, Any, Union, cast

from sqlalchemy import event, update
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Session, col

from backend.core.network.projections.binary.build_control import checkpoint
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import GraphExecutionDeadline
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageBackend

_PENDING_BLOBS_KEY = "_network_binary_pending_blobs"
_ROLLBACK_HOOK_KEY = "_network_binary_rollback_hook"


class _DeadlineReader:
    """Check the graph budget at each provider read boundary."""

    def __init__(self, source: IO[bytes], deadline: GraphExecutionDeadline) -> None:
        self._source = source
        self._deadline = deadline

    def read(self, size: int = -1) -> bytes:
        self._deadline.check()
        chunk = self._source.read(size)
        self._deadline.check()
        return chunk

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._source.seek(offset, whence)

    def tell(self) -> int:
        return self._source.tell()


def _clear_pending_blobs(session: Session) -> None:
    session.info.pop(_PENDING_BLOBS_KEY, None)


def _delete_pending_blobs(session: Session) -> None:
    pending = session.info.pop(_PENDING_BLOBS_KEY, {})
    for storage, blob_keys in pending.values():
        for blob_key in blob_keys:
            try:
                storage.delete(blob_key)
            except ObjectNotFoundError:
                continue


def _install_blob_rollback_hooks(session: Session) -> None:
    if session.info.get(_ROLLBACK_HOOK_KEY):
        return
    event.listen(session, "after_commit", _clear_pending_blobs)
    event.listen(session, "after_rollback", _delete_pending_blobs)
    session.info[_ROLLBACK_HOOK_KEY] = True


def put_blob_with_rollback_cleanup(
    session: Session,
    storage: ObjectStorageBackend,
    key: str,
    data: Union[bytes, IO[bytes]],
    *,
    content_type: str,
    deadline: GraphExecutionDeadline | None = None,
) -> None:
    """Upload a new blob and remove it if metadata transaction rolls back."""
    if deadline is not None:
        deadline.check()
    exists = getattr(storage, "exists", None)
    if not callable(exists):
        # Legacy test/dummy backends predate ObjectStorageBackend.exists and
        # cannot prove ownership of a key; never delete through them.
        payload_legacy: Union[bytes, IO[bytes]] = data
        if deadline is not None and hasattr(data, "read"):
            payload_legacy = cast(
                Union[bytes, IO[bytes]],
                _DeadlineReader(cast(IO[bytes], data), deadline),
            )
        checkpoint("blob_upload", 0, 1, force_cancel=True)
        storage.put(key, payload_legacy, content_type=content_type)
        if deadline is not None:
            deadline.check()
        checkpoint("blob_upload", 1, 1, force_cancel=True)
        return
    checkpoint("blob_upload", 0, 1, force_cancel=True)
    existed = bool(exists(key))
    if deadline is not None:
        deadline.check()
    if not existed:
        _install_blob_rollback_hooks(session)
        pending = session.info.setdefault(_PENDING_BLOBS_KEY, {})
        storage_key = id(storage)
        entry = pending.setdefault(storage_key, (storage, set()))
        entry[1].add(key)
    payload_existing: Union[bytes, IO[bytes]] = data
    if deadline is not None and hasattr(data, "read"):
        payload_existing = cast(
            Union[bytes, IO[bytes]],
            _DeadlineReader(cast(IO[bytes], data), deadline),
        )
    try:
        storage.put(key, payload_existing, content_type=content_type)
        if deadline is not None:
            deadline.check()
        checkpoint("blob_upload", 1, 1, force_cancel=True)
    except Exception:
        if not existed:
            try:
                storage.delete(key)
            except ObjectNotFoundError:
                pass
            pending = session.info.get(_PENDING_BLOBS_KEY, {})
            entry = pending.get(id(storage))
            if entry is not None:
                entry[1].discard(key)
        raise


def evict_metadata_overflow(entries: dict[str, Any], *, max_entries: int) -> list[Any]:
    """Drop the oldest entries until the block is back under its cap."""
    evicted: list[Any] = []
    while len(entries) > max_entries:
        oldest_key = min(entries, key=lambda key: cached_at(entries[key]))
        evicted.append(entries.pop(oldest_key))
    return evicted


def cached_at(entry: Any) -> tuple[float, str]:
    if not isinstance(entry, dict):
        return (0.0, "")
    stamp = entry.get("cached_at")
    return (
        float(stamp) if isinstance(stamp, (int, float)) else 0.0,
        str(entry.get("sha256") or ""),
    )


def live_blob_keys(metadata: dict[str, Any]) -> set[str]:
    """Every blob key the artifact block still references."""
    live: set[str] = set()
    for value in metadata.values():
        entries = value.values() if isinstance(value, dict) and "blob_key" not in value else [value]
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("blob_key"), str):
                live.add(entry["blob_key"])
    return live


def delete_superseded_blobs_after_commit(
    session: Session,
    storage: ObjectStorageBackend,
    superseded: list[Any],
    *,
    keep: set[str],
) -> None:
    """Delete superseded blobs only after replacement metadata commits."""
    if not superseded:
        return

    def on_commit(_session: Session) -> None:
        delete_blobs(storage, superseded, keep=keep)

    event.listen(session, "after_commit", on_commit, once=True)


def delete_blobs(
    storage: ObjectStorageBackend,
    superseded: list[Any],
    *,
    keep: set[str],
) -> None:
    """Delete blobs no longer referenced by committed metadata."""
    for entry in superseded:
        if not isinstance(entry, dict):
            continue
        blob_key = entry.get("blob_key")
        if not isinstance(blob_key, str) or blob_key in keep:
            continue
        try:
            storage.delete(blob_key)
        except ObjectNotFoundError:
            continue


def update_projection_binary_metadata(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    metadata: dict[str, Any],
) -> None:
    checkpoint("metadata_write", 0, 1)
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(metadata_json=metadata)
    )
    session.flush()
    set_committed_value(projection, "metadata_json", metadata)
    checkpoint("metadata_write", 1, 1, force_cancel=True)


__all__ = [
    "cached_at",
    "delete_blobs",
    "delete_superseded_blobs_after_commit",
    "evict_metadata_overflow",
    "live_blob_keys",
    "put_blob_with_rollback_cleanup",
    "update_projection_binary_metadata",
]
