"""Write one organization's complete data export as a streamed ZIP.

The archive is written to a local scratch file, member by member, so memory
holds one batch of rows or one read chunk at a time, never a table or a file.

Layout::

    manifest.json          tables, row counts, file counts, generation time
    tables/<table>.jsonl   every row of one organization table, one per line
    data/<table id>.jsonl  every row of one data table at its current version
    files/<table>/<id>/... every original file the organization stored
    files.jsonl            one line per exported file: source row, path, size, hash
    unreadable.jsonl       one line per source that could not be read, with why
"""

from __future__ import annotations

import io
import json
import posixpath
import tempfile
import time
import uuid
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import IO, Any

from sqlalchemy import text
from sqlmodel import col, select

from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.modules.compliance.dlp import DlpScanResult, merge_dlp_results, scan_text
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
from backend.modules.tenants.data_export_contents import (
    ExportTable,
    ResolvedSource,
    StoredFile,
    count_files,
    export_tables,
    file_page,
    file_sources,
    json_value,
    table_rows_statement,
)

FORMAT = "lodge-organization-export"
FORMAT_VERSION = 1

#: Rows fetched per round trip from a table's server-side cursor.
_FETCH_ROWS = 2_000
#: Lines accumulated before one DLP scan; whole lines only, so no pattern is
#: split across scans.
_DLP_CHUNK_BYTES = 1024 * 1024
#: The least time between two progress writes while one table streams.
_PROGRESS_SECONDS = 2.0
#: Files listed per page; each page is read in its own short transaction.
_FILE_PAGE = 500
#: Files at most this large are staged in memory rather than on disk.
_SPOOL_IN_MEMORY = 16 * 1024 * 1024
#: Original files that shrink when deflated. Every other original (PDFs,
#: images, video, office documents) is already compressed, so it is stored.
_COMPRESSIBLE = frozenset(
    {".csv", ".html", ".json", ".jsonl", ".log", ".md", ".sql", ".svg", ".tsv", ".txt", ".xml"}
)

_ENCODINGS = {
    "rows": "One JSON object per line (JSON Lines), UTF-8.",
    "binary": "Binary column values are base64 strings.",
    "decimal": "Exact numeric values are strings, so no precision is lost.",
    "timestamps": "Dates and times are ISO 8601 strings.",
    "intervals": "Time intervals are numbers of seconds.",
}

_SECRETS_POLICY = (
    "Passwords, API key hashes, access tokens, encryption ciphertext, webhook secrets, alert "
    "channel tokens, single sign-on client secrets and connector credentials are never "
    "exported. Every withheld column is listed under its table."
)

SessionFactory = Callable[[], Any]
Progress = Callable[[str, int, int], None]


@dataclass
class ArchiveSummary:
    table_count: int = 0
    row_count: int = 0
    file_count: int = 0
    file_bytes: int = 0
    unreadable_count: int = 0
    work_units: int = 0
    dlp: DlpScanResult = field(default_factory=DlpScanResult)


def _jsonl(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"


class _DlpScanner:
    """Accumulate whole lines and scan them a chunk at a time."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.result = DlpScanResult()
        self._pending: list[str] = []
        self._pending_bytes = 0

    def add(self, line: str) -> None:
        if not self.enabled:
            return
        self._pending.append(line)
        self._pending_bytes += len(line)
        if self._pending_bytes >= _DLP_CHUNK_BYTES:
            self.flush()

    def flush(self) -> None:
        if not self._pending:
            return
        chunk = "".join(self._pending)
        self._pending, self._pending_bytes = [], 0
        self.result = merge_dlp_results(self.result, scan_text(chunk, max_bytes=len(chunk)))


@contextmanager
def _rows_member(
    writer: ArchiveWriter, path: str, scanner: _DlpScanner
) -> Iterator[Callable[[Mapping[str, Any]], None]]:
    """A ZIP member written one JSON row per line, each line DLP-scanned."""

    with writer.sink(path) as sink:
        buffered = io.BufferedWriter(sink, buffer_size=1024 * 1024)

        def write(row: Mapping[str, Any]) -> None:
            line = _jsonl({key: json_value(value) for key, value in row.items()})
            buffered.write(line.encode("utf-8"))
            scanner.add(line)

        try:
            yield write
        finally:
            buffered.flush()
            buffered.detach()


class _ArchiveBuild:
    """One export in progress: the writer, the counters and the side indexes."""

    def __init__(
        self,
        *,
        tenant_id: uuid.UUID,
        archive: zipfile.ZipFile,
        session_factory: SessionFactory,
        checkpoint: Callable[[], None],
        progress: Progress,
        dlp_enabled: bool,
        file_index: IO[bytes],
        unreadable: IO[bytes],
    ) -> None:
        self.tenant_id = tenant_id
        self.writer = ArchiveWriter(archive, checkpoint)
        self.session_factory = session_factory
        self.progress = progress
        self.scanner = _DlpScanner(dlp_enabled)
        self.file_index = file_index
        self.unreadable = unreadable
        self.summary = ArchiveSummary()
        self.done = 0
        self._last_report = 0.0

    def report(self, stage: str, *, throttled: bool = False) -> None:
        now = time.monotonic()
        if throttled and now - self._last_report < _PROGRESS_SECONDS:
            return
        self._last_report = now
        self.progress(stage, self.done, self.summary.work_units)

    def note_unreadable(self, entry: dict[str, Any]) -> None:
        self.unreadable.write(_jsonl(entry).encode("utf-8"))
        self.summary.unreadable_count += 1

    def stream_rows(
        self, path: str, batches: Iterable[Iterable[Mapping[str, Any]]], stage: str
    ) -> int:
        """Write every row of ``batches`` to ``path``; return how many there were."""

        rows = 0
        with _rows_member(self.writer, path, self.scanner) as write:
            for batch in batches:
                for row in batch:
                    write(row)
                    rows += 1
                self.report(f"{stage} ({rows:,} rows)", throttled=True)
        return rows

    def export_tables(self, tables: list[ExportTable]) -> list[dict[str, Any]]:
        entries = []
        for table in tables:
            stage = f"Exporting {table.name.replace('_', ' ')}"
            self.report(stage)
            path = f"tables/{table.name}.jsonl"
            with self.session_factory() as session:
                result = session.execute(
                    text(table_rows_statement(table)),
                    {"tenant_id": self.tenant_id},
                    execution_options={"stream_results": True, "max_row_buffer": _FETCH_ROWS},
                )
                keys = tuple(result.keys())
                batches = (
                    (dict(zip(keys, row)) for row in batch)
                    for batch in result.partitions(_FETCH_ROWS)
                )
                rows = self.stream_rows(path, batches, stage)
            entries.append(
                {
                    "name": table.name,
                    "file": path,
                    "rows": rows,
                    "withheld_columns": list(table.withheld),
                }
            )
            self.summary.row_count += rows
            self.done += 1
        return entries

    def export_data_tables(self, table_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
        from backend.core.tables.storage.tiered_read import TieredReadError, open_row_stream

        entries = []
        for table_id in table_ids:
            try:
                with self.session_factory() as session:
                    table = session.get(DataTable, table_id)
                    if table is None:
                        continue
                    entry: dict[str, Any] = {
                        "id": str(table.id),
                        "name": table.display_name,
                        "project_id": str(table.project_id),
                        "branch_id": str(table.project_branch_id)
                        if table.project_branch_id
                        else None,
                    }
                    stage = f"Exporting data table {table.display_name}"
                    self.report(stage)
                    path = f"data/{table.id}.jsonl"
                    try:
                        with open_row_stream(session, table) as stream:
                            rows = self.stream_rows(path, stream.iter_batches(), stage)
                    except TieredReadError as exc:
                        self.note_unreadable(
                            {
                                "kind": "data_table",
                                **entry,
                                "reason": "The stored rows of this data table could not be read.",
                                "detail": type(exc).__name__,
                            }
                        )
                        continue
                entries.append({**entry, "file": path, "rows": rows})
                self.summary.row_count += rows
            finally:
                self.done += 1
        return entries

    def copy_file(self, stored: StoredFile) -> None:
        """Copy one stored object into the archive as one complete member.

        The object is staged first because some stored encodings can only be
        decrypted whole: a failure then happens before the member exists,
        never halfway through it.
        """

        compressible = posixpath.splitext(stored.path)[1].lower() in _COMPRESSIBLE
        with tempfile.SpooledTemporaryFile(_SPOOL_IN_MEMORY, "w+b") as spool:
            try:
                size = get_object_storage().download_to(stored.key, spool)
            except ObjectNotFoundError:
                self.note_unreadable(
                    {
                        "kind": "file",
                        "source": stored.source,
                        "id": stored.row_id,
                        "reason": "The stored file no longer exists.",
                    }
                )
                return
            spool.seek(0)
            self.writer.stream(
                stored.path,
                spool,  # type: ignore[arg-type]
                compress_type=None if compressible else zipfile.ZIP_STORED,
            )
        member = self.writer.members[-1]
        if member["bytes"] != size:
            raise IOError("The archived file is incomplete")
        entry = {
            "source": stored.source,
            "id": stored.row_id,
            "path": stored.path,
            "bytes": size,
            "sha256": member["sha256"],
        }
        self.file_index.write(_jsonl(entry).encode("utf-8"))
        self.summary.file_count += 1
        self.summary.file_bytes += size

    def copy_files(self, sources: list[ResolvedSource], total: int) -> None:
        after: tuple[str, str] | None = None
        seen = 0
        while True:
            with self.session_factory() as session:
                page = file_page(session, self.tenant_id, sources, after=after, limit=_FILE_PAGE)
            if not page:
                return
            for stored in page:
                self.report(f"Copying files ({seen:,} of {total:,})", throttled=True)
                self.copy_file(stored)
                seen += 1
                self.done += 1
            after = (page[-1].source, page[-1].row_id)


def build_archive(
    *,
    tenant_id: uuid.UUID,
    payload: IO[bytes],
    session_factory: SessionFactory,
    checkpoint: Callable[[], None],
    progress: Progress,
    dlp_enabled: bool,
) -> ArchiveSummary:
    """Write the organization's export into ``payload``; return what it holds.

    ``checkpoint`` runs between every chunk written (lease and deadline);
    ``progress`` publishes the stage, units done and units planned (and raises
    when the administrator cancels). The caller binds the organization's
    storage scope.
    """

    with session_factory() as session:
        tables = export_tables(session)
        data_table_ids = list(
            session.exec(
                select(DataTable.id)
                .where(col(DataTable.tenant_id) == tenant_id)
                .order_by(col(DataTable.id))
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        sources = file_sources(session)
        total_files = count_files(session, tenant_id, sources)
    generated_at = utcnow().isoformat()

    with (
        tempfile.TemporaryFile("w+b") as file_index,
        tempfile.TemporaryFile("w+b") as unreadable,
        zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive,
    ):
        build = _ArchiveBuild(
            tenant_id=tenant_id,
            archive=archive,
            session_factory=session_factory,
            checkpoint=checkpoint,
            progress=progress,
            dlp_enabled=dlp_enabled,
            file_index=file_index,
            unreadable=unreadable,
        )
        summary = build.summary
        summary.work_units = len(tables) + len(data_table_ids) + total_files
        table_entries = build.export_tables(tables)
        data_entries = build.export_data_tables(data_table_ids)
        summary.table_count = len(table_entries) + len(data_entries)
        build.copy_files(sources, total_files)

        build.report("Finishing the archive")
        build.scanner.flush()
        summary.dlp = build.scanner.result
        for path, index in (("files.jsonl", file_index), ("unreadable.jsonl", unreadable)):
            index.seek(0)
            build.writer.stream(path, index)  # type: ignore[arg-type]
        build.writer.json(
            "manifest.json",
            {
                "format": FORMAT,
                "version": FORMAT_VERSION,
                "organization_id": str(tenant_id),
                "generated_at": generated_at,
                "completed_at": utcnow().isoformat(),
                "consistency": (
                    "Each table is read in its own transaction, so tables reflect slightly "
                    "different moments while the export runs."
                ),
                "encodings": _ENCODINGS,
                "secrets": _SECRETS_POLICY,
                "tables": table_entries,
                "data_tables": data_entries,
                "files": {
                    "count": summary.file_count,
                    "bytes": summary.file_bytes,
                    "index": "files.jsonl",
                },
                "unreadable": {"count": summary.unreadable_count, "index": "unreadable.jsonl"},
                "totals": {
                    "tables": summary.table_count,
                    "rows": summary.row_count,
                    "files": summary.file_count,
                },
            },
        )
    return summary


__all__ = ["ArchiveSummary", "build_archive"]
