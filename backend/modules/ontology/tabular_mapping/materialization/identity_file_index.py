"""Build immutable file coverage without sharing database sessions with readers."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func, or_, text
from sqlmodel import Session, SQLModel, col, select

from backend.config import settings
from backend.core.io.postgres_copy import copy_insert_values
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.identity_files import DataTableIdentityFileIndex as Coverage
from backend.models.tables.identity_files import DataTableIdentityFilePosition as Position
from backend.modules.ontology.tabular_mapping.common import _json_hash
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key
from backend.modules.ontology.tabular_mapping.materialization.progress import report_progress
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    reserve_scratch,
)


def identity_configuration(table_id: uuid.UUID, validation: Any, schema: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "datatable_id": str(table_id),
        "columns": [[name, str(schema.field(name).type)] for name in validation.identity_columns],
        "allow_blank": validation.allow_blank_identity_values,
    }


def coverage_scope(table: Any, *, visible: bool = False) -> list[Any]:
    return [
        col(Coverage.datatable_id) == table.id,
        col(Coverage.project_id) == table.project_id,
        col(Coverage.tenant_id).is_not_distinct_from(table.tenant_id),
        (
            or_(
                main_owned_clause(Coverage),
                owned_by_clause(Coverage, current_project_branch_id()),
            )
            if visible
            else col(Coverage.project_branch_id).is_not_distinct_from(table.project_branch_id)
        ),
    ]


class IdentityFileIndexBuilder:
    """Observe bounded physical batches; publish only on the owning DB thread."""

    def __init__(
        self,
        session: Session,
        *,
        table: Any,
        run: Any,
        validation: Any,
        progress_callback: Any = None,
        metrics: dict[str, float] | None = None,
    ):
        self.session, self.validation = session, validation
        self.table = SimpleNamespace(
            **{
                name: getattr(table, name)
                for name in ("id", "project_id", "tenant_id", "project_branch_id")
            }
        )
        self.source_branch_id = table.project_branch_id
        self.table.project_branch_id = run.project_branch_id
        self.run_id = run.id
        self.progress_callback = progress_callback
        self.metrics = metrics if metrics is not None else {}
        self.temporary = tempfile.TemporaryDirectory(prefix="lodge-identity-index-")
        self.root = Path(self.temporary.name)
        try:
            self.reservation = reserve_scratch(
                self.root.parent,
                scratch=self.root,
                desired_bytes=512 * 1024 * 1024,
                minimum_bytes=64 * 1024,
                free_reserve_bytes=256 * 1024 * 1024,
            )
        except Exception:
            self.temporary.cleanup()
            raise
        self.db = sqlite3.connect(self.root / "positions.sqlite", check_same_thread=False)
        self.lock = threading.Lock()
        self.disabled = False
        self._change_files: dict[Any, Any] = {}
        self.db.executescript("""
            PRAGMA journal_mode=OFF; PRAGMA cache_size=-4096;
            CREATE TABLE ready(file TEXT, fingerprint TEXT, object_key TEXT, total INTEGER,
                PRIMARY KEY(file,fingerprint)) WITHOUT ROWID;
            CREATE TABLE files(id INTEGER PRIMARY KEY, file TEXT, fingerprint TEXT, config TEXT,
                object_key TEXT, total INTEGER, scanned INTEGER DEFAULT 0,
                UNIQUE(file,fingerprint));
            CREATE TABLE positions(file INTEGER, pos INTEGER, key TEXT,
                PRIMARY KEY(file,pos)) WITHOUT ROWID;
        """)
        rows = session.execute(
            select(
                Coverage.file_id,
                Coverage.identity_fingerprint,
                Coverage.parquet_object_key,
                Coverage.physical_rows,
            ).where(*coverage_scope(table, visible=True), col(Coverage.complete).is_(True))
        ).yield_per(500)
        for file, fingerprint, object_key, total in rows:
            self.db.execute(
                "INSERT OR IGNORE INTO ready VALUES (?,?,?,?)",
                (str(file), fingerprint, object_key, total),
            )
        self.db.commit()

    def close(self) -> None:
        with self.lock:
            self.db.close()
            self.reservation.release()
            self.temporary.cleanup()

    def observe(self, file: Any, start: int, batch: Any, total: int, schema: Any) -> None:
        if self.disabled or not set(self.validation.identity_columns).issubset(batch.column_names):
            return
        config = identity_configuration(self.table.id, self.validation, schema)
        fingerprint = _json_hash(config)
        file_id = str(file.id)
        with self.lock:
            ready = self.db.execute(
                "SELECT object_key,total FROM ready WHERE file=? AND fingerprint=?",
                (file_id, fingerprint),
            ).fetchone()
            if ready:
                if ready != (file.parquet_object_key, total):
                    raise ValueError("identity index immutable file binding changed")
                return
            if file.row_count != total:
                raise ValueError("identity index physical footer count differs from source file")
            row = self.db.execute(
                "SELECT id,scanned,total FROM files WHERE file=? AND fingerprint=?",
                (file_id, fingerprint),
            ).fetchone()
            if row is None:
                if start != 0:
                    return
                inserted = self.db.execute(
                    "INSERT INTO files(file,fingerprint,config,object_key,total) "
                    "VALUES (?,?,?,?,?)",
                    (file_id, fingerprint, json.dumps(config), file.parquet_object_key, total),
                )
                row = (inserted.lastrowid, 0, total)
            local_id, scanned, expected = row
            if expected != total:
                raise ValueError("identity index source changed during physical scan")
            if start > scanned:
                return
            skip = max(0, scanned - start)
            if skip >= batch.num_rows:
                return
            selected = batch.select(self.validation.identity_columns).slice(skip)
            for offset in range(0, selected.num_rows, 2000):
                page = selected.slice(offset, 2000).to_pylist()
                values = [
                    (
                        local_id,
                        scanned + offset + i,
                        _safe_row_key(
                            datatable_id=self.table.id, validation=self.validation, row=value
                        ),
                    )
                    for i, value in enumerate(page)
                ]
                self.db.executemany("INSERT INTO positions VALUES (?,?,?)", values)
                self.db.commit()
                if (self.root / "positions.sqlite").stat().st_size > self.reservation.limit_bytes:
                    self.disabled = True
                    self.metrics["identity_index_capacity_fallback"] = 1
                    return
            end = start + batch.num_rows
            if end > total:
                raise ValueError("identity index physical positions exceed source footer")
            self.db.execute("UPDATE files SET scanned=? WHERE id=?", (end, local_id))
            self.db.commit()

    def observe_change(self, batch: Any, schema: Any) -> None:
        if batch.operation != "insert" or not batch.rows:
            return
        import pyarrow as pa

        file_id, start = batch.locators[0]
        if batch.locators != [(file_id, start + i) for i in range(len(batch.rows))]:
            raise ValueError("change batch physical positions are not contiguous")
        file = self._change_files.get(file_id)
        if file_id not in self._change_files:
            file = self.session.exec(
                select(DataTableFile).where(
                    col(DataTableFile.id) == file_id,
                    col(DataTableFile.datatable_id) == self.table.id,
                    col(DataTableFile.tenant_id).is_not_distinct_from(self.table.tenant_id),
                    col(DataTableFile.project_branch_id).is_not_distinct_from(
                        self.source_branch_id
                    ),
                    col(DataTableFile.content) == "data",
                )
            ).first()
            self._change_files[file_id] = file
        if file is not None:
            self.observe(
                file, start, pa.Table.from_pylist(batch.rows, schema=schema), file.row_count, schema
            )

    def publish(self) -> None:
        if self.disabled:
            return
        with self.lock:
            files = self.db.execute(
                "SELECT id,file,fingerprint,config,object_key,total FROM files "
                "WHERE scanned=total ORDER BY id"
            ).fetchall()
            total = sum(row[-1] for row in files)
            if not files:
                return
            completed = 0
            report_progress(self.progress_callback, "indexing_source_records", completed, total)
            for local_id, file_id, fingerprint, config, object_key, count in files:
                started = time.perf_counter()
                published = self._publish_file(
                    local_id,
                    uuid.UUID(file_id),
                    fingerprint,
                    json.loads(config),
                    object_key,
                    count,
                    lambda done: report_progress(
                        self.progress_callback, "indexing_source_records", completed + done, total
                    ),
                )
                self.metrics["identity_index_publish_seconds"] = (
                    self.metrics.get("identity_index_publish_seconds", 0)
                    + time.perf_counter()
                    - started
                )
                if not published:
                    continue
                completed += count
                report_progress(self.progress_callback, "indexing_source_records", completed, total)
                self.db.execute(
                    "INSERT OR IGNORE INTO ready VALUES (?,?,?,?)",
                    (file_id, fingerprint, object_key, count),
                )
                self.db.execute("DELETE FROM positions WHERE file=?", (local_id,))
                self.db.execute("DELETE FROM files WHERE id=?", (local_id,))
                self.db.commit()

    def _publish_file(
        self,
        local_id: int,
        file_id: uuid.UUID,
        fingerprint: str,
        config: dict[str, Any],
        object_key: str,
        count: int,
        progress: Any,
    ) -> bool:
        table = self.table
        valid = self.session.exec(
            select(DataTableFile)
            .join(DataTable, col(DataTable.id) == col(DataTableFile.datatable_id))
            .where(
                col(DataTable.project_id) == table.project_id,
                col(DataTableFile.id) == file_id,
                col(DataTableFile.datatable_id) == table.id,
                col(DataTableFile.tenant_id).is_not_distinct_from(table.tenant_id),
                col(DataTableFile.project_branch_id).is_not_distinct_from(self.source_branch_id),
                col(DataTableFile.content) == "data",
                col(DataTableFile.parquet_object_key) == object_key,
                col(DataTableFile.row_count) == count,
            )
        ).first()
        if valid is None:
            raise ValueError("identity index source file scope or immutable binding mismatch")
        locked = self.session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": f"identity-index:{table.id}:{table.project_branch_id}:{fingerprint}"},
        ).scalar_one()
        if not locked:
            self.metrics["identity_index_busy_fallback"] = 1
            return False
        existing = self.session.exec(
            select(Coverage).where(
                *coverage_scope(table),
                col(Coverage.file_id) == file_id,
                col(Coverage.identity_fingerprint) == fingerprint,
            )
        ).first()
        if existing is not None:
            if existing.complete:
                if existing.parquet_object_key != object_key or existing.physical_rows != count:
                    raise ValueError("identity index immutable file binding changed")
                self.metrics["identity_index_files_reused"] = (
                    self.metrics.get("identity_index_files_reused", 0) + 1
                )
                return True
            self.session.delete(existing)
            self.session.flush()
        admitted_rows, admitted_files = self.session.execute(
            select(
                func.coalesce(func.sum(Coverage.physical_rows), 0), func.count(col(Coverage.id))
            ).where(*coverage_scope(table), col(Coverage.identity_fingerprint) == fingerprint)
        ).one()
        estimated_bytes = (admitted_rows + count) * 512 + (admitted_files + 1) * (
            4096 + len(json.dumps(config).encode("utf-8"))
        )
        if estimated_bytes > settings.materialization_identity_index_max_bytes:
            self.metrics["identity_index_capacity_fallback"] = 1
            self.disabled = True
            return False
        coverage = Coverage(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            project_branch_id=table.project_branch_id,
            datatable_id=table.id,
            file_id=file_id,
            identity_fingerprint=fingerprint,
            parquet_object_key=object_key,
            identity_configuration=config,
            builder_run_id=self.run_id,
            physical_rows=count,
        )
        self.session.add(coverage)
        self.session.flush()
        cursor = self.db.execute(
            "SELECT pos,key FROM positions WHERE file=? ORDER BY pos", (local_id,)
        )
        scanned = indexed = invalid = 0
        while page := cursor.fetchmany(2000):
            progress(scanned)
            values = []
            for position, key in page:
                if position != scanned:
                    raise ValueError("identity index is missing a physical position")
                scanned += 1
                if key is None:
                    invalid += 1
                else:
                    values.append(
                        {"coverage_id": coverage.id, "position": position, "row_key": key}
                    )
            indexed += copy_insert_values(
                self.session, table=SQLModel.metadata.tables[Position.__tablename__], values=values
            )
        if scanned != count or indexed + invalid != count:
            raise ValueError("identity index coverage is incomplete")
        coverage.indexed_rows, coverage.invalid_rows, coverage.complete = indexed, invalid, True
        self.session.add(coverage)
        self.session.flush()
        self.metrics["identity_index_positions_inserted"] = (
            self.metrics.get("identity_index_positions_inserted", 0) + indexed
        )
        self.metrics["identity_index_files_built"] = (
            self.metrics.get("identity_index_files_built", 0) + 1
        )

        return True
