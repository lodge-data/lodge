"""Bounded, repeatable input for affected-identity materialization."""

from __future__ import annotations

import io
import sqlite3
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from backend.core.tables.storage.row_scan import arrow_column_tuples, rows_at_positions
from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    reserve_scratch,
)

_MAX_BYTES = 512 * 1024 * 1024
_RESERVE_BYTES = 2 * 1024 * 1024 * 1024


class SelectedSourceCapacityError(RuntimeError):
    """The affected input cannot fit its admitted scratch allocation."""


class _CapacityFile(io.FileIO):
    def __init__(self, path: Path, check: Callable[[int], None]) -> None:
        super().__init__(path, "wb")
        self.check = check

    def write(self, data: Any) -> int:
        self.check(self.tell() + len(data))
        return super().write(data)


class SelectedSource:
    """Keep identity membership on disk and construct only selected Python rows.

    A source snapshot is scanned at most once to collect affected observations.
    Later preparation/relationship passes read this spool, never the full table.
    """

    def __init__(self, *, check: Callable[[], None]) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="lodge-selected-source-")
        self.root = Path(self._temporary.name)
        self._reservation = None
        self._db: sqlite3.Connection | None = None
        self.check = check
        self.count = 0
        self._schema: pa.Schema | None = None
        self._sequence = 0
        self._payload_bytes = 0
        try:
            self._reservation = reserve_scratch(
                self.root.parent,
                scratch=self.root,
                desired_bytes=_MAX_BYTES,
                minimum_bytes=16 * 1024 * 1024,
                free_reserve_bytes=_RESERVE_BYTES,
            )
            self._db = sqlite3.connect(self.root / "selection.sqlite")
            self.db.executescript(
                "PRAGMA cache_size=-4096; PRAGMA temp_store=FILE;"
                "CREATE TABLE affected(key TEXT PRIMARY KEY) WITHOUT ROWID;"
                "CREATE TABLE batches(seq INTEGER PRIMARY KEY, first_row INTEGER, rows INTEGER);"
            )
        except BaseException:
            self.close()
            raise

    @property
    def db(self) -> sqlite3.Connection:
        assert self._db is not None
        return self._db

    def close(self) -> None:
        try:
            if self._db is not None:
                self._db.close()
                self._db = None
        finally:
            try:
                self._temporary.cleanup()
            finally:
                if self._reservation is not None:
                    self._reservation.release()
                    self._reservation = None

    def _check_capacity(self, incoming: int = 0) -> None:
        self.check()
        assert self._reservation is not None
        metadata_bytes = sum(path.stat().st_size for path in self.root.glob("selection.sqlite*"))
        if metadata_bytes + self._payload_bytes + incoming > self._reservation.limit_bytes:
            raise SelectedSourceCapacityError("affected input exceeded reserved scratch capacity")

    def add_keys(self, keys: Sequence[str]) -> None:
        self.db.executemany("INSERT OR IGNORE INTO affected VALUES (?)", ((key,) for key in keys))
        self.db.commit()
        self._check_capacity()

    def key_batches(self, size: int = 500) -> Iterator[list[str]]:
        cursor = self.db.execute("SELECT key FROM affected ORDER BY key")
        try:
            while batch := cursor.fetchmany(size):
                self.check()
                yield [row[0] for row in batch]
        finally:
            cursor.close()

    def contains(self, keys: Sequence[str | None]) -> list[bool]:
        # SQLite's parameter ceiling is independent of the source batch size.
        matches: set[str] = set()
        for start in range(0, len(keys), 500):
            page = [key for key in keys[start : start + 500] if key is not None]
            if page:
                placeholders = ",".join("?" for _ in page)
                matches.update(
                    row[0]
                    for row in self.db.execute(
                        f"SELECT key FROM affected WHERE key IN ({placeholders})", page
                    )
                )
        return [key in matches for key in keys]

    def append(self, table: pa.Table | pa.RecordBatch) -> None:
        self._check_capacity()
        self._schema = table.schema
        if not table.num_rows:
            return
        if isinstance(table, pa.RecordBatch):
            table = pa.Table.from_batches([table])
        path = self.root / f"rows-{self._sequence}.parquet"
        with _CapacityFile(path, self._check_capacity) as destination:
            pq.write_table(table, destination)
        self._payload_bytes += path.stat().st_size
        self.db.execute(
            "INSERT INTO batches VALUES (?,?,?)", (self._sequence, self.count, table.num_rows)
        )
        self.db.commit()
        self.count += table.num_rows
        self._sequence += 1
        self._check_capacity()

    def collect(
        self,
        stream: TieredRowStream,
        *,
        identity_columns: Sequence[str],
        row_key: Callable[[dict[str, Any]], str | None],
    ) -> None:
        if stream.iter_arrow_columns is not None:
            for table in stream.iter_arrow_columns(stream.columns):
                self.check()
                identities = table.select(list(identity_columns)).to_pylist()
                mask = self.contains([row_key(row) for row in identities])
                self.append(table.filter(pa.array(mask, type=pa.bool_())))
        else:
            for rows in stream.iter_batches():
                self.check()
                mask = self.contains([row_key(row) for row in rows])
                selected = [row for row, keep in zip(rows, mask) if keep]
                if selected:
                    self.append(pa.Table.from_pylist(selected))

    def stream(
        self, *, columns: Sequence[str], snapshot_token: str, schema: pa.Schema | None = None
    ) -> TieredRowStream:
        def arrow_batches(selected: Sequence[str], offset: int = 0) -> Iterator[Any]:
            if self.count == 0:
                typed = self._schema if self._schema is not None else schema
                yield pa.table(
                    {
                        name: pa.array([], type=typed.field(name).type)
                        if typed is not None and name in typed.names
                        else pa.nulls(0)
                        for name in selected
                    }
                )
                return
            # Native reducers consume Arrow on their own thread. Each immutable
            # reader owns its connection; the staging writer stays on its owner.
            with closing(
                sqlite3.connect(
                    (self.root / "selection.sqlite").as_uri() + "?mode=ro",
                    uri=True,
                    # Native consumers may finalize on their caller thread.
                    # This read-only connection belongs to one serial iterator.
                    check_same_thread=False,
                )
            ) as reader:
                cursor = reader.execute(
                    "SELECT seq, first_row, rows FROM batches WHERE first_row+rows>? ORDER BY seq",
                    (offset,),
                )
                for sequence, first, _count in cursor:
                    # RowSource owns progress/cancellation during these replay
                    # reads, including the native reduction monitor.
                    table = pq.read_table(self.root / f"rows-{sequence}.parquet")
                    arrays = [
                        table[name] if name in table.column_names else pa.nulls(table.num_rows)
                        for name in selected
                    ]
                    yield pa.table(arrays, names=list(selected)).slice(max(0, offset - first))

        def batches(offset: int = 0) -> Iterator[list[dict[str, Any]]]:
            for table in arrow_batches(columns, offset):
                if table.num_rows:
                    yield table.to_pylist()

        return TieredRowStream(
            columns=list(columns),
            source="transaction_changes",
            row_count=self.count,
            iter_batches=batches,
            iter_batches_from=batches,
            iter_columns=lambda selected: (
                arrow_column_tuples(table, selected) for table in arrow_batches(selected)
            ),
            iter_arrow_columns=arrow_batches,
            take_rows=lambda positions: rows_at_positions(batches(), positions),
            snapshot_token=snapshot_token,
        )
