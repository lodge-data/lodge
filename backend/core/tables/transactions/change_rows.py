"""Disk-backed, bounded row batches for a certified transaction change range."""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Literal

import pyarrow as pa
import pyarrow.parquet as pq

from backend.core.tables.duckdb.merge import _batch_rows_for, _conform_to_schema
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.storage.parquet import _get_backend
from backend.core.tables.transactions.ancestry import ChangeEvidenceUnavailable
from backend.modules.object_storage.range_reader import RangeReader
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    ScratchReservationCapacityError,
    reserve_scratch,
)


@dataclass(frozen=True)
class RowChangeBatch:
    transaction_id: uuid.UUID
    operation: Literal["insert", "delete"]
    rows: list[dict[str, Any]]
    locators: list[tuple[uuid.UUID, int]]


class _CapacityFile(io.FileIO):
    def __init__(self, path: Path, capacity: Callable[[int], None]) -> None:
        super().__init__(path, "wb")
        self.capacity = capacity

    def write(self, data: Any) -> int:
        self.capacity(len(data))
        return super().write(data)


class _RangeFile(io.RawIOBase):
    """Seekable Arrow input over authenticated ranges, with exact-offset fallback."""

    def __init__(
        self, reader: RangeReader, fallback: Callable[[], BinaryIO], check: Callable[[], None]
    ):
        self.reader = reader
        self.fallback = fallback
        self.check = check
        self.local: BinaryIO | None = None
        self.position = 0

    def _local(self) -> BinaryIO:
        if self.local is None:
            self.local = self.fallback()
        return self.local

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        if self.closed:
            raise ValueError("I/O operation on closed file")
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.tell()
        self.check()
        if whence == io.SEEK_END:
            try:
                size = self.reader.size if self.local is None else self.local.seek(0, io.SEEK_END)
            except NotImplementedError:
                size = self._local().seek(0, io.SEEK_END)
            offset += size
        elif whence == io.SEEK_CUR:
            offset += self.position
        elif whence != io.SEEK_SET:
            raise ValueError("invalid seek origin")
        if offset < 0:
            raise ValueError("negative seek position")
        self.position = offset
        return offset

    def read(self, size: int = -1) -> bytes:
        self.tell()
        self.check()
        if self.local is None:
            try:
                remaining = max(0, self.reader.size - self.position)
                length = remaining if size < 0 else min(size, remaining)
                if length > 8 * 1024 * 1024:
                    # Arrow may request a whole wide column chunk. Retain the
                    # existing local reader instead of buffering it twice here.
                    self._local()
                else:
                    chunks = []
                    for start in range(0, length, 1024 * 1024):
                        self.check()
                        count = min(1024 * 1024, length - start)
                        chunk = self.reader.read(self.position + start, count)
                        if len(chunk) != count:
                            raise ChangeEvidenceUnavailable("incomplete_parquet_byte_range")
                        chunks.append(chunk)
                    data = b"".join(chunks)
            except NotImplementedError:
                self._local()
        if self.local is not None:
            self.local.seek(self.position)
            data = self.local.read(size)
        self.position += len(data)
        return data

    def close(self) -> None:
        if self.local is not None:
            self.local.close()
        super().close()


class ChangeRows:
    """Stage complete change evidence before exposing it to an output writer."""

    def __init__(
        self,
        root: Path,
        columns: Sequence[str] | None,
        batch_rows: int,
        check: Callable[[], None],
        max_scratch_bytes: int,
        *,
        allow_thread_handoff: bool = False,
    ) -> None:
        self.root = root
        self.reservation = reserve_scratch(
            root.parent,
            scratch=root,
            desired_bytes=max_scratch_bytes,
            minimum_bytes=64 * 1024,
            free_reserve_bytes=256 * 1024 * 1024,
        )
        self.downloaded_bytes = 0
        self.decoded_data_rows = 0
        self.schema_acquisition_bytes = 0
        self._completed_bytes = 0
        self._active_path: Path | None = None
        self.columns = list(dict.fromkeys(columns)) if columns is not None else None
        self.arrow_schema: pa.Schema | None = None
        self.batch_rows = batch_rows
        self.check = check
        # Arrow consumers may take over a reader while its caller is blocked.
        # Opt-in permits that sequential handoff, never concurrent DB use.
        self.db = sqlite3.connect(
            root / "changes.sqlite", check_same_thread=not allow_thread_handoff
        )
        self.db.execute("PRAGMA journal_mode=OFF")
        self.db.execute("PRAGMA cache_size=-4096")
        self.db.executescript(
            "CREATE TABLE seen(file TEXT, pos INTEGER, PRIMARY KEY(file,pos)) WITHOUT ROWID;"
            "CREATE TABLE pending(file TEXT, pos INTEGER, PRIMARY KEY(file,pos)) WITHOUT ROWID;"
            "CREATE TABLE batches(seq INTEGER PRIMARY KEY, tx TEXT, operation TEXT, path TEXT);"
        )
        self.inserted_rows = 0
        self.deleted_rows = 0
        self.sequence = 0
        self.objects: dict[str, Path] = {}
        self._vector_rows: dict[str, int] = {}

    def close(self) -> None:
        try:
            self.db.close()
        finally:
            self.reservation.release()

    def _capacity(self, incoming: int = 0) -> None:
        used = self._completed_bytes + (self.root / "changes.sqlite").stat().st_size
        if self._active_path is not None and self._active_path.exists():
            used += self._active_path.stat().st_size
        if (
            used + incoming > self.reservation.limit_bytes
            or shutil.disk_usage(self.root).free < incoming + 256 * 1024 * 1024
        ):
            raise ScratchReservationCapacityError(
                "transaction changes exceed reserved scratch capacity"
            )

    def _local_object(self, key: str) -> Path:
        self.check()
        if key not in self.objects:
            path = self.root / f"object-{len(self.objects)}.parquet"
            stored_bytes = _get_backend().stored_size(key)
            self._capacity(stored_bytes)
            self._active_path = path
            with _CapacityFile(path, self._capacity) as destination:
                _get_backend().download_to(key, destination)
            self.downloaded_bytes += stored_bytes
            self._completed_bytes += path.stat().st_size
            self._active_path = None
            self._capacity()
            self.objects[key] = path
        return self.objects[key]

    def parquet(self, key: str) -> pq.ParquetFile:
        return pq.ParquetFile(self._local_object(key))

    @contextmanager
    def _delete_parquet(self, key: str) -> Iterator[pq.ParquetFile]:
        create_reader = getattr(_get_backend(), "range_reader", None)
        if key in self.objects or create_reader is None:
            with self.parquet(key) as parquet:
                yield parquet
            return
        reader = None
        try:
            try:
                reader = create_reader(key)
            except NotImplementedError:
                with self.parquet(key) as parquet:
                    yield parquet
                return
            with _RangeFile(
                reader, lambda: self._local_object(key).open("rb"), self.check
            ) as source:
                with pq.ParquetFile(source) as parquet:
                    yield parquet
        finally:
            if reader is not None:
                self.downloaded_bytes += reader.downloaded_bytes

    def parquet_schema(self, key: str) -> pa.Schema:
        """Parse the exact footer; count physical bytes including fallback probes."""
        if key in self.objects:
            return self.parquet(key).schema_arrow
        backend = _get_backend()
        reader = None
        try:
            create_reader = getattr(backend, "range_reader", None)
            if create_reader is not None:
                reader = create_reader(key)
                return self._schema_from_ranges(reader)
        except NotImplementedError:
            # Legacy and noncanonical encrypted layouts retain full authentication.
            if self._active_path is not None:
                self._active_path.unlink(missing_ok=True)
                self._active_path = None
        finally:
            if reader is not None:
                self.downloaded_bytes += reader.downloaded_bytes
        return self.parquet(key).schema_arrow

    def _schema_from_ranges(self, reader: RangeReader) -> pa.Schema:
        self.check()
        size = reader.size
        if size < 12:
            raise ChangeEvidenceUnavailable("invalid_parquet_schema_file_size")
        tail = reader.read(size - 8, 8)
        if tail[-4:] != b"PAR1":
            raise ChangeEvidenceUnavailable("invalid_parquet_schema_footer")
        footer_size = int.from_bytes(tail[:4], "little")
        if footer_size < 1 or footer_size > size - 12:
            raise ChangeEvidenceUnavailable("invalid_parquet_schema_footer_size")
        self.check()
        self._capacity(footer_size + 12)
        header = reader.read(0, 4)
        if header != b"PAR1":
            raise ChangeEvidenceUnavailable("invalid_parquet_schema_header")
        path = self.root / f"schema-footer-{uuid.uuid4()}.parquet"
        self._active_path = path

        def check_capacity(incoming: int) -> None:
            self.check()
            self._capacity(incoming)

        with _CapacityFile(path, check_capacity) as out:
            out.write(header)
            offset = size - footer_size - 8
            for position in range(0, footer_size, 1024 * 1024):
                self.check()
                out.write(reader.read(offset + position, min(1024 * 1024, footer_size - position)))
            out.write(tail)
        self._completed_bytes += path.stat().st_size
        self._active_path = None
        self.check()
        return pq.read_schema(path)

    def add_vector(self, key: str, *, pending: bool, row_count: int) -> None:
        if key in self._vector_rows:
            if self._vector_rows[key] != row_count:
                raise ChangeEvidenceUnavailable("delete_vector_row_count_mismatch")
            return
        parquet = self.parquet(key)
        if parquet.metadata.num_rows != row_count:
            raise ChangeEvidenceUnavailable("delete_vector_row_count_mismatch")
        if not {"file_id", "pos"}.issubset(parquet.schema_arrow.names):
            raise ChangeEvidenceUnavailable("invalid_delete_vector_schema")
        for batch in parquet.iter_batches(batch_size=self.batch_rows, columns=["file_id", "pos"]):
            self.check()
            self._capacity(batch.num_rows * 256 + 65536)
            for file, position in zip(batch.column(0).to_pylist(), batch.column(1).to_pylist()):
                try:
                    file = str(uuid.UUID(str(file)))
                except ValueError as exc:
                    raise ChangeEvidenceUnavailable("invalid_delete_file_id") from exc
                if isinstance(position, bool) or not isinstance(position, int) or position < 0:
                    raise ChangeEvidenceUnavailable("invalid_delete_position")
                inserted = self.db.execute(
                    "INSERT OR IGNORE INTO seen VALUES (?,?)", (file, position)
                )
                if pending and inserted.rowcount:
                    self.db.execute("INSERT OR IGNORE INTO pending VALUES (?,?)", (file, position))
            self.db.commit()
        self._vector_rows[key] = row_count

    def _columns(self, names: Sequence[str]) -> list[str]:
        return (
            self.columns
            if self.columns is not None
            else [name for name in names if not is_internal_column(name)]
        )

    def _project(self, table: pa.Table) -> pa.Table:
        assert self.arrow_schema is not None
        return _conform_to_schema(table, self.arrow_schema)

    def stage(
        self,
        transaction_id: uuid.UUID,
        operation: Literal["insert", "delete"],
        table: pa.Table,
        file_id: uuid.UUID,
        positions: list[int],
    ) -> None:
        if not table.num_rows:
            return
        self.check()
        table = self._project(table)
        # Payload and locators are separate columns, avoiding collisions with user column names.
        payload = pa.table(
            {
                "row": pa.StructArray.from_arrays(
                    [table[name].combine_chunks() for name in table.column_names],
                    names=table.column_names,
                ),
                "position": positions,
            }
        )
        path = self.root / f"batch-{self.sequence}.parquet"
        self._capacity(payload.nbytes * 2 + 65536)
        self._active_path = path
        with _CapacityFile(path, self._capacity) as destination:
            pq.write_table(payload, destination)
        self._completed_bytes += path.stat().st_size
        self._active_path = None
        self._capacity()
        self.db.execute(
            "INSERT INTO batches VALUES (?,?,?,?)",
            (self.sequence, str(transaction_id), operation, json.dumps([str(path), str(file_id)])),
        )
        self.sequence += 1
        if operation == "insert":
            self.inserted_rows += table.num_rows
        else:
            self.deleted_rows += table.num_rows
        self.db.commit()

    def inserts(
        self, transaction_id: uuid.UUID, file_id: uuid.UUID, key: str, row_count: int
    ) -> None:
        parquet = self.parquet(key)
        if parquet.metadata.num_rows != row_count:
            raise ChangeEvidenceUnavailable("delta_row_count_mismatch")
        columns = [
            name
            for name in self._columns(parquet.schema_arrow.names)
            if name in parquet.schema_arrow.names
        ]
        offset = 0
        for batch in parquet.iter_batches(
            batch_size=min(self.batch_rows, _batch_rows_for(parquet, 8 * 1024 * 1024)),
            columns=columns,
        ):
            self.decoded_data_rows += batch.num_rows
            self.stage(
                transaction_id,
                "insert",
                pa.Table.from_batches([batch]),
                file_id,
                list(range(offset, offset + batch.num_rows)),
            )
            offset += batch.num_rows

    def deletes(self, transaction_id: uuid.UUID, file_id: uuid.UUID, key: str) -> None:
        with self._delete_parquet(key) as parquet:
            self._stage_deletes(transaction_id, file_id, parquet)

    def _stage_deletes(
        self, transaction_id: uuid.UUID, file_id: uuid.UUID, parquet: pq.ParquetFile
    ) -> None:
        positions = (
            row[0]
            for row in self.db.execute(
                "SELECT pos FROM pending WHERE file=? ORDER BY pos", (str(file_id),)
            )
        )
        for table, selected in self._position_batches(parquet, positions):
            self.stage(transaction_id, "delete", table, file_id, selected)

    def _position_batches(self, parquet: pq.ParquetFile, positions: Any) -> Iterator[Any]:
        from backend.core.tables.transactions.position_batches import iter_position_batches

        columns = [
            name
            for name in self._columns(parquet.schema_arrow.names)
            if name in parquet.schema_arrow.names
        ]

        def decoded(count: int) -> None:
            self.decoded_data_rows += count

        yield from iter_position_batches(
            parquet,
            positions,
            columns=columns,
            batch_rows=self.batch_rows,
            check=self.check,
            decoded=decoded,
        )

    def read_positions(self, key: str, positions: Any) -> Iterator[Any]:
        """Read exact live locators without altering certified change batches."""
        with self._delete_parquet(key) as parquet:
            for table, selected in self._position_batches(parquet, positions):
                yield self._project(table), selected

    def iter_batches(self) -> Iterator[RowChangeBatch]:
        for transaction, operation, encoded in self.db.execute(
            "SELECT tx,operation,path FROM batches ORDER BY seq"
        ):
            self.check()
            path, file = json.loads(encoded)
            table = pq.read_table(path)
            yield RowChangeBatch(
                uuid.UUID(transaction),
                operation,
                table["row"].to_pylist(),
                [(uuid.UUID(file), p) for p in table["position"].to_pylist()],
            )
