"""Worker-only leases and cooperative cancellation for the protected ledger."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from typing import Any, Iterator

from sqlalchemy import delete, insert, update
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import principal_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.workers.access_context import require_system_access


class TransferCancelled(Exception):
    """Cancellation was durably requested by the initiating principal."""


class TransferLeaseLost(Exception):
    """Another delivery owns this transfer; this worker must stop writing."""


@dataclass(frozen=True)
class PlannedEntry:
    ordinal: int
    source_type: str
    source_id: uuid.UUID
    parent_type: str | None
    parent_id: uuid.UUID | None
    name: str
    relative_path: str


@contextmanager
def ledger_session() -> Iterator[Session]:
    # A live viewer scope must never carry over to the ledger maintenance pool.
    # require_system_access also refuses this path inside every HTTP request.
    from backend.workers.runtime import get_session

    # Progress and leases belong to the project control plane, including while
    # a content phase temporarily restores the viewer's selected branch.
    with principal_scope(None), selected_branch_scope(None):
        require_system_access()
        with get_session() as session:
            yield session


def claim(job_id: uuid.UUID) -> tuple[uuid.UUID, dict[str, Any]] | None:
    with ledger_session() as session:
        job = session.get(LibraryTransfer, job_id, with_for_update=True)
        now = utcnow()
        if (
            job is None
            or job.state not in ("queued", "running")
            or (job.state == "running" and job.lease_until is not None and job.lease_until > now)
        ):
            return None
        if job.cancel_requested:
            job.state, job.finished_at = "cancelled", now
            session.add(job)
            session.commit()
            return None
        lease = uuid.uuid4()
        job.state, job.lease_token, job.lease_until = "running", lease, now + timedelta(seconds=90)
        job.started_at = job.started_at or now
        job.updated_at = now
        session.add(job)
        session.commit()
        return lease, {
            "project_id": job.project_id,
            "tenant_id": job.tenant_id,
            "request": job.request,
        }


class TransferControl:
    def __init__(self, job_id: uuid.UUID, lease: uuid.UUID) -> None:
        self.job_id, self.lease = job_id, lease
        self._last_poll = float("-inf")
        self._label: str | None = None

    def _active(self, session: Session) -> LibraryTransfer:
        job = session.get(LibraryTransfer, self.job_id, with_for_update=True)
        if job is None or job.state != "running" or job.lease_token != self.lease:
            raise TransferLeaseLost()
        if job.cancel_requested:
            raise TransferCancelled()
        job.lease_until = utcnow() + timedelta(seconds=90)
        job.updated_at = utcnow()
        return job

    def start_plan(self) -> bool:
        """Resume a completed plan, or discard a crash-interrupted partial plan."""
        with ledger_session() as session:
            job = self._active(session)
            if job.plan_ready:
                return False
            session.execute(
                delete(LibraryTransferEntry).where(col(LibraryTransferEntry.job_id) == self.job_id)
            )
            job.total = job.completed = job.results_count = 0
            session.add(job)
            session.commit()
            return True

    def append_plan(self, entries: list[dict[str, Any]]) -> None:
        if not entries:
            return
        with ledger_session() as session:
            job = self._active(session)
            if job.plan_ready:
                raise RuntimeError("A completed transfer plan cannot change")
            session.execute(
                insert(LibraryTransferEntry), [dict(entry, job_id=self.job_id) for entry in entries]
            )
            job.total += len(entries)
            session.add(job)
            session.commit()

    def finish_plan(self) -> None:
        with ledger_session() as session:
            job = self._active(session)
            job.plan_ready = True
            session.add(job)
            session.commit()

    def next_entry(self) -> PlannedEntry | None:
        """Read one durable pending item without copying a historical payload to HTTP."""
        with ledger_session() as session:
            job = self._active(session)
            if not job.plan_ready:
                raise RuntimeError("The transfer plan is incomplete")
            entry = session.exec(
                select(LibraryTransferEntry)
                .where(
                    LibraryTransferEntry.job_id == self.job_id,
                    LibraryTransferEntry.state == "pending",
                )
                .order_by(col(LibraryTransferEntry.ordinal))
                .limit(1)
            ).first()
            result = (
                PlannedEntry(
                    entry.ordinal,
                    entry.source_type,
                    entry.source_id,
                    entry.parent_type,
                    entry.parent_id,
                    entry.name,
                    entry.relative_path,
                )
                if entry is not None
                else None
            )
            session.add(job)
            session.commit()
            return result

    def copied_parent(self, entry: PlannedEntry, destination: uuid.UUID) -> uuid.UUID:
        if entry.parent_id is None:
            return destination
        with ledger_session() as session:
            self._active(session)
            parent = session.exec(
                select(LibraryTransferEntry).where(
                    LibraryTransferEntry.job_id == self.job_id,
                    LibraryTransferEntry.source_type == entry.parent_type,
                    LibraryTransferEntry.source_id == entry.parent_id,
                    LibraryTransferEntry.state == "copied",
                )
            ).first()
            if parent is None or parent.target is None or parent.target.get("type") != "folder":
                raise RuntimeError("The copied parent folder is unavailable")
            return uuid.UUID(parent.target["id"])

    def record_export(self, ordinal: int, evidence: dict[str, Any]) -> None:
        with ledger_session() as session:
            job = self._active(session)
            entry = session.get(LibraryTransferEntry, (self.job_id, ordinal), with_for_update=True)
            if entry is None or not job.plan_ready or entry.state != "pending":
                raise TransferLeaseLost()
            entry.state, entry.evidence = "exported", evidence
            job.completed += 1
            session.add_all([entry, job])
            session.commit()

    def restart_archive(self) -> None:
        """A recovered download must rebuild the whole ZIP, including prior members."""
        with ledger_session() as session:
            job = self._active(session)
            if not job.plan_ready or job.request["operation"] != "download":
                raise RuntimeError("The download plan is unavailable")
            session.execute(
                update(LibraryTransferEntry)
                .where(col(LibraryTransferEntry.job_id) == self.job_id)
                .values(state="pending", evidence={})
            )
            job.completed = 0
            session.add(job)
            session.commit()

    def stage_archive(self, key: str) -> None:
        """Persist cleanup intent before the first external archive write."""
        with ledger_session() as session:
            job = self._active(session)
            job.archive_key = key
            job.filename = None
            session.add(job)
            session.commit()

    def forget_archive(self, key: str) -> None:
        with ledger_session() as session:
            job = session.get(LibraryTransfer, self.job_id, with_for_update=True)
            if job is not None and job.archive_key == key and job.state != "succeeded":
                job.archive_key = None
                session.add(job)
                session.commit()

    def poll(self, *, label: str | None = None) -> None:
        """Bound long-loop cancellation latency without a transaction for every row."""
        if monotonic() - self._last_poll >= 1 or (label is not None and label != self._label):
            self.checkpoint(label=label)

    def checkpoint(
        self, *, label: str | None = None, total: int | None = None, completed: int | None = None
    ) -> None:
        if label is not None and label not in {
            "Inspecting selected items",
            "Copying",
            "Preparing archive",
            "Uploading archive",
        }:
            raise ValueError("Transfer progress must use a content-free phase label")
        with ledger_session() as session:
            job = self._active(session)
            if label is not None:
                job.current_label = label
            if total is not None:
                job.total = total
            if completed is not None:
                job.completed = completed
            session.add(job)
            session.commit()
        self._last_poll = monotonic()
        if label is not None:
            self._label = label

    def finish(
        self,
        state: str,
        *,
        error: str | None = None,
        archive_key: str | None = None,
        filename: str | None = None,
    ) -> bool:
        with ledger_session() as session:
            job = session.get(LibraryTransfer, self.job_id, with_for_update=True)
            if job is None or job.state != "running" or job.lease_token != self.lease:
                return False
            job.state = "cancelled" if job.cancel_requested else state
            if job.state == "succeeded":
                pending = session.exec(
                    select(LibraryTransferEntry.ordinal)
                    .where(
                        LibraryTransferEntry.job_id == self.job_id,
                        LibraryTransferEntry.state == "pending",
                    )
                    .limit(1)
                ).first()
                if not job.plan_ready or pending is not None or job.completed != job.total:
                    raise RuntimeError("The transfer plan has not completed")
                if job.request["operation"] == "download" and (not archive_key or not filename):
                    raise RuntimeError("The complete download archive is missing")
            job.error = error if job.state == "failed" else None
            job.message = (
                "Copies already completed remain in the destination."
                if job.request["operation"] == "copy"
                and job.results_count
                and job.state != "succeeded"
                else None
            )
            if job.state == "succeeded":
                job.archive_key, job.filename = archive_key, filename
                job.completed = job.total
            job.lease_until = None
            job.current_label = None
            job.finished_at = job.updated_at = utcnow()
            session.add(job)
            session.commit()
            return job.state == "succeeded"
