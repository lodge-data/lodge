"""Bounded DuckDB scratch storage for Arrow-backed materialization reductions."""

from __future__ import annotations

import fcntl
import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from itertools import chain
from math import ceil
from pathlib import Path
from types import MappingProxyType
from typing import Any, Sequence

from backend.core.ops.native_memory import release_native_memory
from backend.modules.ontology.tabular_mapping.materialization.resource_budget import (
    MaterializationMemoryCapacityError,
    configured_native_memory_bytes,
    materialization_resource_budget,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    ScratchReservation,
    ScratchReservationCapacityError,
    reserve_scratch,
)

_MAX_SCRATCH_BYTES = 4 * 1024 * 1024 * 1024
_MIN_SCRATCH_BYTES = 512 * 1024 * 1024
_FREE_SPACE_RESERVE_BYTES = 2 * 1024 * 1024 * 1024
_MONITOR_INTERVAL_SECONDS = 0.1
_ORPHAN_MIN_AGE_SECONDS = 60
_SCRATCH_PREFIX = "lodge-native-reductions-"
_ORDINAL = "__lodge_prepare_ordinal"


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class NativeReductionStore:
    """One bounded DuckDB database populated from projected Arrow passes."""

    def __init__(
        self,
        rows: RowSource,
        columns: Sequence[str],
        *,
        materialize: bool = True,
        disk_backed: bool = False,
    ) -> None:
        import duckdb

        batches = rows.iter_arrow_columns(list(dict.fromkeys(columns)))
        if batches is None:
            raise ValueError("row source has no native Arrow reader")
        self._rows = rows
        self._scratch = tempfile.TemporaryDirectory(prefix=_SCRATCH_PREFIX)
        scratch = Path(self._scratch.name)
        self._owner_lock: Any = None
        self._reservation: ScratchReservation | None = None
        self._disk_backed = disk_backed
        self._connections: list[Any] = []
        self._closed = False
        self._con: Any = None
        self._materialized_source_path: Path | None = None
        self._arrow_types: dict[str, Any] = {}
        self.source_estimate: ProjectedSizeEstimate | None = None
        self.actual_source_encoded_bytes = 0
        try:
            self.resource_budget = self.refresh_resource_budget()
            try:
                self._memory_limit_bytes = self.resource_budget.native_memory_bytes(
                    configured_native_memory_bytes()
                )
            except MaterializationMemoryCapacityError as exc:
                raise NativeReductionCapacityError(
                    str(exc), **self.resource_budget.diagnostics()
                ) from None
            _cleanup_orphan_scratch(scratch.parent, current=scratch)
            self._owner_lock = (scratch / ".owner.lock").open("a+b")
            fcntl.flock(self._owner_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            desired = min(
                _MAX_SCRATCH_BYTES,
                max(
                    0,
                    (shutil.disk_usage(scratch.parent).free - _FREE_SPACE_RESERVE_BYTES)
                    // self.resource_budget.concurrent_jobs,
                ),
            )
            try:
                self._reservation = reserve_scratch(
                    scratch.parent,
                    scratch=scratch,
                    desired_bytes=desired,
                    minimum_bytes=_MIN_SCRATCH_BYTES,
                    free_reserve_bytes=_FREE_SPACE_RESERVE_BYTES,
                )
            except ScratchReservationCapacityError as exc:
                raise NativeReductionCapacityError(str(exc)) from None
            self._scratch_limit_bytes = self._reservation.limit_bytes
            self._database = str(scratch / "reductions.duckdb") if disk_backed else ":memory:"
            self._con = duckdb.connect(self._database)
            self._configure(scratch)
            if materialize:
                self.source_estimate = self.require_projected_source_fit(rows, columns)
                self._load(batches)
            else:
                self._register(batches)
            self._column_types = self._describe_source()
        except BaseException as original:
            try:
                self.close()
            except BaseException as cleanup_error:
                original.add_note(f"native scratch cleanup also failed: {cleanup_error!r}")
            raise

    def __enter__(self) -> NativeReductionStore:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def connection(self) -> Any:
        return self._con

    @property
    def memory_limit_bytes(self) -> int:
        return self._memory_limit_bytes

    @property
    def scratch_limit_bytes(self) -> int:
        return self._scratch_limit_bytes

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        first_error: BaseException | None = None
        for connection in self._connections:
            try:
                connection.close()
            except BaseException as exc:
                first_error = first_error or exc
        self._connections.clear()
        if self._con is not None:
            try:
                self._con.close()
            except BaseException as exc:
                first_error = first_error or exc
            self._con = None
        if self._owner_lock is not None:
            try:
                fcntl.flock(self._owner_lock.fileno(), fcntl.LOCK_UN)
            except BaseException as exc:
                first_error = first_error or exc
            try:
                self._owner_lock.close()
            except BaseException as exc:
                first_error = first_error or exc
            self._owner_lock = None
        if self._reservation is not None:
            try:
                self._reservation.release()
            except BaseException as exc:
                first_error = first_error or exc
            self._reservation = None
        try:
            self._scratch.cleanup()
        except BaseException as exc:
            first_error = first_error or exc
        # The DuckDB database and its Arrow scans are gone. Hand their pages
        # back now: sibling worker processes share this container's charge and
        # admit against it while this job's Python side keeps running.
        release_native_memory()
        if first_error is not None:
            raise first_error

    def column_type(self, column: str) -> str:
        return self._column_types[column]

    def column_arrow_type(self, column: str) -> Any | None:
        return self._arrow_types.get(column)

    def refresh_resource_budget(self) -> Any:
        """Refresh RSS and cgroup-current immediately before path admission."""

        release_native_memory()
        self.resource_budget = materialization_resource_budget()
        for name, value in self.resource_budget.diagnostics().items():
            self._rows.record_event(f"runtime.native_memory_admission_{name}", items=value)
        return self.resource_budget

    def estimate_projected_bytes(
        self,
        rows: RowSource,
        columns: Sequence[str],
        *,
        sample_rows: int = 5_000,
    ) -> ProjectedSizeEstimate:
        """Estimate encoded input size from bounded real Arrow buffers."""

        batches = rows.iter_arrow_columns(columns)
        if batches is None:
            raise ValueError("row source has no native Arrow reader")
        sampled_rows = 0
        sampled_bytes = 0
        for batch in batches:
            rows.probe()
            sampled_rows += batch.num_rows
            sampled_bytes += batch.nbytes
            if sampled_rows >= sample_rows:
                break
        estimated = 0 if sampled_rows == 0 else ceil(sampled_bytes * rows.count / sampled_rows)
        return ProjectedSizeEstimate(
            sampled_rows=sampled_rows,
            sampled_bytes=sampled_bytes,
            estimated_encoded_bytes=estimated,
        )

    def require_projected_source_fit(
        self,
        rows: RowSource,
        columns: Sequence[str],
        *,
        scratch_multiplier: int = 3,
    ) -> ProjectedSizeEstimate:
        budget = self.refresh_resource_budget()
        try:
            self._memory_limit_bytes = min(
                self._memory_limit_bytes,
                budget.native_memory_bytes(configured_native_memory_bytes()),
            )
        except MaterializationMemoryCapacityError as exc:
            raise NativeReductionCapacityError(str(exc), **budget.diagnostics()) from None
        self.connection.execute(f"SET memory_limit = '{self._memory_limit_bytes}B'")
        estimate = self.estimate_projected_bytes(rows, columns)
        required = estimate.estimated_encoded_bytes * scratch_multiplier
        if required > self._scratch_limit_bytes:
            raise NativeReductionCapacityError(
                "native materialization projected encoded input and working space "
                "exceed the reserved scratch capacity"
            )
        return estimate

    def release_registered_source(self) -> None:
        self.connection.unregister("lodge_source")

    def register_arrow_source(self, rows: RowSource, columns: Sequence[str]) -> None:
        """Register a fresh projected pass after consuming an earlier reader."""

        batches = rows.iter_arrow_columns(list(dict.fromkeys(columns)))
        if batches is None:
            raise ValueError("row source has no native Arrow reader")
        self._register(batches)
        self._column_types = self._describe_source()

    def additional_connection(self) -> Any:
        if not self._disk_backed:
            raise RuntimeError("additional connections require a disk-backed store")
        import duckdb

        connection = duckdb.connect(self._database)
        self._connections.append(connection)
        return connection

    def close_connection(self, connection: Any) -> None:
        if connection in self._connections:
            self._connections.remove(connection)
        connection.close()

    def recycle_connection(self) -> None:
        if not self._disk_backed:
            raise RuntimeError("cannot recycle an in-memory reduction store")
        self.connection.close()
        import duckdb

        self._con = duckdb.connect(self._database)
        self._configure(Path(self._scratch.name))

    def materialize_source(self, rows: RowSource, columns: Sequence[str]) -> None:
        """Spool one numbered source pass for repeatable narrow local projections."""

        import pyarrow.parquet as pq

        batches = rows.iter_arrow_columns(columns)
        if batches is None:
            raise ValueError("row source has no native Arrow reader")
        self.source_estimate = self.require_projected_source_fit(rows, columns)
        reader = _numbered_reader(self._capacity_checked_batches(batches))
        self._arrow_types.update(
            (field.name, field.type) for field in reader.schema if field.name != _ORDINAL
        )
        path = Path(self._scratch.name) / "source.parquet"
        writer = pq.ParquetWriter(path, reader.schema, compression="zstd")
        try:
            for batch in reader:
                rows.probe()
                writer.write_batch(batch)
                self._check_capacity()
        finally:
            writer.close()
        self._materialized_source_path = path
        self.register_materialized_source(columns)
        try:
            self._column_types.update(self._describe_source())
        finally:
            self.release_registered_source()

    def register_materialized_source(self, columns: Sequence[str]) -> None:
        """Expose one local projected spool scan as ``lodge_source``."""

        import pyarrow as pa
        import pyarrow.parquet as pq

        if self._materialized_source_path is None:
            raise RuntimeError("materialized source spool is unavailable")
        parquet = pq.ParquetFile(self._materialized_source_path)
        selected = list(dict.fromkeys([*columns, _ORDINAL]))
        schema = pa.schema(parquet.schema_arrow.field(column) for column in selected)
        batches = parquet.iter_batches(batch_size=5_000, columns=selected)
        self.connection.register("lodge_source", pa.RecordBatchReader.from_batches(schema, batches))

    def _configure(self, scratch: Path) -> None:
        self._configure_connection(self._con, scratch)
        if self._disk_backed:
            self._con.execute("SET checkpoint_threshold = '1TB'")
            self._con.execute("PRAGMA disable_checkpoint_on_shutdown")

    def _configure_connection(self, connection: Any, scratch: Path) -> None:
        spill = str(scratch / "spill").replace("'", "''")
        temp_limit = f"{self._scratch_limit_bytes}B"
        connection.execute(f"SET temp_directory = '{spill}'")
        connection.execute(f"SET max_temp_directory_size = '{temp_limit}'")
        connection.execute(f"SET memory_limit = '{self._memory_limit_bytes}B'")
        connection.execute("SET enable_external_access = false")
        connection.execute("SET preserve_insertion_order = false")
        connection.execute("SET threads = 1")

    def execute(
        self,
        statement: str,
        parameters: Sequence[Any] | None = None,
        *,
        connection: Any | None = None,
    ) -> Any:
        """Execute while enforcing cancellation, disk reserve, and scratch cap."""

        target = connection or self.connection
        self._rows.probe()
        stopped = threading.Event()
        failure: list[BaseException] = []

        def _monitor() -> None:
            while not stopped.wait(_MONITOR_INTERVAL_SECONDS):
                try:
                    self._rows.probe()
                    self._check_capacity()
                except BaseException as exc:  # preserve the run's cancellation error
                    failure.append(exc)
                    target.interrupt()
                    return

        monitor = threading.Thread(target=_monitor, name="materialization-native-monitor")
        monitor.daemon = True
        monitor.start()
        result: Any = None
        caught: BaseException | None = None
        try:
            result = target.execute(statement, parameters or [])
        except BaseException as exc:
            caught = exc
        finally:
            stopped.set()
            monitor.join()
        if failure:
            raise failure[0]
        if source_error := self._rows.source_error:
            raise source_error
        if caught is not None:
            raise caught
        self._check_capacity()
        return result

    def _check_capacity(self) -> None:
        scratch = Path(self._scratch.name)
        used = _directory_bytes(scratch)
        free = shutil.disk_usage(scratch.parent).free
        capacity = (
            f"used_bytes={used}, limit_bytes={self._scratch_limit_bytes}, "
            f"free_bytes={free}, reserve_bytes={_FREE_SPACE_RESERVE_BYTES}"
        )
        if used > self._scratch_limit_bytes:
            raise NativeReductionCapacityError(
                f"native materialization scratch exceeded its bounded capacity ({capacity})",
                used_bytes=used,
                limit_bytes=self._scratch_limit_bytes,
                free_bytes=free,
                reserve_bytes=_FREE_SPACE_RESERVE_BYTES,
            )
        if free < _FREE_SPACE_RESERVE_BYTES:
            raise NativeReductionCapacityError(
                "native materialization scratch reached the required free-space reserve "
                f"({capacity})",
                used_bytes=used,
                limit_bytes=self._scratch_limit_bytes,
                free_bytes=free,
                reserve_bytes=_FREE_SPACE_RESERVE_BYTES,
            )

    def _describe_source(self) -> dict[str, str]:
        return {
            str(row[0]): str(row[1]).upper()
            for row in self.execute("DESCRIBE lodge_source").fetchall()
        }

    def _load(self, batches: Any) -> None:
        reader = _numbered_reader(self._capacity_checked_batches(batches))
        self._arrow_types.update(
            (field.name, field.type) for field in reader.schema if field.name != _ORDINAL
        )
        self.connection.register("lodge_arrow_source", reader)
        try:
            self.execute("CREATE TABLE lodge_source AS SELECT * FROM lodge_arrow_source")
        finally:
            self.connection.unregister("lodge_arrow_source")

    def _register(self, batches: Any) -> None:
        reader = _numbered_reader(batches)
        self._arrow_types.update(
            (field.name, field.type) for field in reader.schema if field.name != _ORDINAL
        )
        self.connection.register("lodge_source", reader)

    def _capacity_checked_batches(self, batches: Any) -> Any:
        encoded = 0
        for batch in batches:
            encoded += batch.nbytes
            self.actual_source_encoded_bytes = encoded
            if encoded * 3 > self._scratch_limit_bytes:
                raise NativeReductionCapacityError(
                    "native materialization actual encoded input and working space "
                    "exceed the reserved scratch capacity"
                )
            yield batch


def _numbered_reader(batches: Any) -> Any:
    import pyarrow as pa

    tables = iter(batches)
    try:
        first = next(tables)
    except StopIteration as exc:
        raise RuntimeError("native Arrow row source yielded no typed batches") from exc

    def _numbered() -> Any:
        offset = 0
        for table in chain((first,), tables):
            ordinals = pa.array(range(offset, offset + table.num_rows), type=pa.int64())
            offset += table.num_rows
            numbered = table.append_column(_ORDINAL, ordinals)
            if isinstance(numbered, pa.RecordBatch):
                yield numbered
            else:
                yield from numbered.to_batches()

    schema = first.schema.append(pa.field(_ORDINAL, pa.int64()))
    return pa.RecordBatchReader.from_batches(schema, _numbered())


class NativeReductionCapacityError(MaterializationMemoryCapacityError):
    """The bounded local scratch budget cannot safely execute a reduction."""

    def __init__(self, message: str, **diagnostics: int) -> None:
        super().__init__(message)
        self.diagnostics = MappingProxyType(dict(diagnostics))


def is_duckdb_out_of_memory(error: BaseException) -> bool:
    """Recognize DuckDB memory failures without importing its exception type."""

    return (
        error.__class__.__name__ == "OutOfMemoryException"
        or "out of memory error" in str(error).lower()
    )


class NativeReductionInputError(RuntimeError):
    """The source cannot be represented by the typed native reducer."""


@dataclass(frozen=True)
class ProjectedSizeEstimate:
    sampled_rows: int
    sampled_bytes: int
    estimated_encoded_bytes: int


def _directory_bytes(root: Path) -> int:
    total = 0
    for directory, _subdirectories, filenames in os.walk(root):
        for filename in filenames:
            try:
                total += (Path(directory) / filename).stat().st_size
            except FileNotFoundError:
                continue
    return total


def _cleanup_orphan_scratch(parent: Path, *, current: Path) -> None:
    cutoff = time.time() - _ORPHAN_MIN_AGE_SECONDS
    for candidate in parent.glob(f"{_SCRATCH_PREFIX}*"):
        if candidate == current or not candidate.is_dir():
            continue
        try:
            if candidate.stat().st_mtime > cutoff:
                continue
            lock = (candidate / ".owner.lock").open("a+b")
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                continue
            try:
                shutil.rmtree(candidate)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
                lock.close()
        except FileNotFoundError:
            continue
