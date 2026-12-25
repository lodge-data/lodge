"""Fresh Iceberg copy storage owned by one uncommitted destination."""

from __future__ import annotations

import hashlib
import logging
import shutil
import uuid
from collections.abc import Mapping, Sequence
from contextvars import copy_context
from pathlib import Path
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.destination_rows import selection_head
from backend.core.tables.iceberg import table_identifier
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.iceberg.metered_fileio import WarehouseFile, observe_warehouse_outputs
from backend.core.tables.iceberg.writer import LODGE_IDEMPOTENCY_PROP, MANIFEST_PROPERTIES
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.transaction_allocations import ObjectAllocation

_PENDING = "lodge_fresh_iceberg_copies"
_COMMITTED = "lodge_committed_iceberg_copies"
_FAILED = "lodge_failed_iceberg_copies"
logger = logging.getLogger(__name__)


class FreshIcebergCopy:
    def __init__(
        self,
        session: Session,
        source: DataTable,
        destination: DataTable,
        user: AuthUser,
        schema: Any,
        head: Mapping[str, Any],
        columns: Sequence[str],
        allocation: ObjectAllocation,
    ):
        from backend.core.auth.project_access import verify_project_access
        from backend.core.middleware.principal_context import get_access_principal
        from backend.core.tables.transactions.common import _assert_datatable_write_scope

        principal = get_access_principal()
        if principal is None or (principal.kind, principal.principal_id) != (
            user.principal_kind,
            user.user_id,
        ):
            raise PermissionError("Fresh copy storage requires its current initiating person")
        verify_project_access(
            session, destination.project_id, user, capability="asset.write.content"
        )
        _assert_datatable_write_scope(destination)
        if (
            selection_head(session, source, columns, operation="export")["manifest"]
            != head["manifest"]
        ):
            raise PermissionError("Selected table changed before storage creation")
        self._create(session, destination, schema, allocation)

    @classmethod
    def for_branch(
        cls,
        session: Session,
        source: DataTable,
        destination: DataTable,
        schema: Any,
        pinned: Mapping[str, Any],
        allocation: ObjectAllocation,
    ) -> FreshIcebergCopy:
        from backend.core.tables.access.branch_copies import begin_branch_copy
        from backend.core.tables.transactions.common import _assert_datatable_write_scope

        if begin_branch_copy(session, source, destination) != dict(pinned):
            raise PermissionError("Branch source changed before storage creation")
        _assert_datatable_write_scope(destination)
        copy = cls.__new__(cls)
        copy._create(session, destination, schema, allocation)
        return copy

    def _create(
        self, session: Session, destination: DataTable, schema: Any, allocation: ObjectAllocation
    ) -> None:
        from backend.core.tables.iceberg import get_catalog

        if (
            allocation.project_id != destination.project_id
            or allocation.target_id != destination.id
        ):
            raise PermissionError("Fresh catalog requires its exact output allocation")
        if allocation.owner_transaction != session.scalar(
            text("SELECT pg_current_xact_id()::text")
        ):
            raise PermissionError("Fresh catalog requires its owning transaction")
        self.identifier = table_identifier(
            destination.project_id, destination.id, tenant_id=destination.tenant_id
        )
        self.catalog = get_catalog()
        if catalog_pointer(*self.identifier).location is not None:
            raise PermissionError("Copy storage must be a new independent table")
        warehouse = self.catalog.properties["warehouse"].rstrip("/")
        self.location = f"{warehouse}/{self.identifier[0]}/{self.identifier[1]}"
        self.metadata_location: str | None = None
        self.outputs: dict[str, WarehouseFile] = {}
        self.allocation = allocation
        self.allocations: set[str] = set()
        self.scope = copy_context()
        self.table: Any = None
        self.transaction = session.get_nested_transaction() or session.get_transaction()
        if self.transaction is None:
            raise RuntimeError("Fresh storage requires an active database transaction")
        session.info.setdefault(_PENDING, {}).setdefault(self.transaction, []).append(self)
        self.catalog.create_namespace_if_not_exists(self.identifier[0])
        with observe_warehouse_outputs(self._record_output):
            self.table = self.catalog.create_table(
                self.identifier,
                schema=schema,
                location=self.location,
                properties=MANIFEST_PROPERTIES,
            )
        self.metadata_location = self.table.metadata_location

    def _record_output(self, output: WarehouseFile) -> None:
        if not output.location.startswith(self.location.rstrip("/") + "/"):
            raise PermissionError("Copy output is outside its fresh storage allocation")
        if output.location not in self.outputs:
            if output.exists():
                raise FileExistsError("Copy output already exists")
            self.allocation.register([output.location], storage_kind="iceberg_file")
            self.outputs[output.location] = output
            self.allocations.add(output.location)

    @property
    def reference(self) -> str:
        return f"iceberg://{self.identifier[0]}/{self.identifier[1]}"

    def put(self, path: Path) -> tuple[str, int]:
        location = self.table.location_provider().new_data_location(f"{uuid.uuid4()}.parquet")
        with observe_warehouse_outputs(self._record_output):
            with path.open("rb") as source, self.table.io.new_output(location).create() as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
        return location, path.stat().st_size

    def finish(self, artifacts: Sequence[Mapping[str, Any]]) -> int:
        with observe_warehouse_outputs(self._record_output):
            self.table.add_files(
                [str(artifact["key"]) for artifact in artifacts],
                snapshot_properties={LODGE_IDEMPOTENCY_PROP: f"copy:{self.identifier[1]}"},
            )
        self.metadata_location = self.table.metadata_location
        snapshot = self.table.current_snapshot()
        if snapshot is None:
            raise RuntimeError("Copied table did not create a snapshot")
        return snapshot.snapshot_id

    def artifact_manifest(self, data_files: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """Bind metadata and manifest bytes as well as the staged row files."""
        known = {str(item["key"]): dict(item) for item in data_files}
        for location, output in self.outputs.items():
            if location not in known:
                with output.open() as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
                known[location] = {"key": location, "size": len(output), "sha256": digest}
        return list(known.values())

    def discard(self) -> None:
        # The catalog row lock remains held throughout external cleanup. A
        # concurrent commit cannot replace the owned pointer between its check
        # and removal. Only outputs captured before our own writes are removed.
        with self.catalog.engine.begin() as connection:
            params = {
                "catalog": self.catalog.name,
                "namespace": self.identifier[0],
                "table": self.identifier[1],
            }
            current = connection.scalar(
                text(
                    "SELECT metadata_location FROM iceberg_tables WHERE catalog_name=:catalog "
                    "AND table_namespace=:namespace AND table_name=:table FOR UPDATE NOWAIT"
                ),
                params,
            )
            if current is not None and current not in self.allocations:
                raise RuntimeError("Fresh copy catalog now belongs to another publication")
            if current is not None:
                deleted = connection.scalar(
                    text(
                        "DELETE FROM iceberg_tables WHERE catalog_name=:catalog "
                        "AND table_namespace=:namespace AND table_name=:table "
                        "AND metadata_location=:owned RETURNING metadata_location"
                    ),
                    {**params, "owned": current},
                )
                if deleted != current:
                    raise RuntimeError("Fresh copy catalog ownership changed")
            failed = []
            for location, output in list(self.outputs.items()):
                try:
                    output.owner.delete(location)
                except FileNotFoundError:
                    self.outputs.pop(location)
                except Exception:
                    failed.append(location)
                    logger.exception("Fresh copy output cleanup failed: %s", location)
                else:
                    self.outputs.pop(location)
            if failed:
                raise OSError(f"Fresh copy cleanup needs retry for {len(failed)} outputs")


def retry_failed_copy_cleanup(session: OrmSession) -> int:
    """Retry retained failed compensations without losing the other owned copies."""
    failed = []
    for copy in session.info.pop(_FAILED, []):
        try:
            copy.scope.run(copy.discard)
        except Exception:
            failed.append(copy)
            logger.exception("Fresh copy cleanup retained for retry: %s", copy.identifier)
    if failed:
        session.info[_FAILED] = failed
    return len(failed)


@event.listens_for(OrmSession, "after_commit")
def _committed(session: OrmSession) -> None:
    if session.info.get(_PENDING):
        session.info.setdefault(_COMMITTED, set()).add(
            session.get_nested_transaction() or session.get_transaction()
        )


@event.listens_for(OrmSession, "after_transaction_end")
def _settle(session: OrmSession, transaction: SessionTransaction) -> None:
    pending = session.info.get(_PENDING)
    if not pending:
        return
    copies = pending.pop(transaction, [])
    committed = session.info.get(_COMMITTED, set())
    succeeded = transaction in committed
    committed.discard(transaction)
    if succeeded and transaction.parent is not None:
        pending.setdefault(transaction.parent, []).extend(copies)
    elif not succeeded:
        for copy in reversed(copies):
            try:
                copy.scope.run(copy.discard)
            except Exception:
                session.info.setdefault(_FAILED, []).append(copy)
                logger.exception("Fresh copy cleanup retained for retry: %s", copy.identifier)
    if not pending:
        session.info.pop(_PENDING, None)
        session.info.pop(_COMMITTED, None)
