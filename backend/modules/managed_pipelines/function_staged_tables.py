"""Input tables too large to pass to a function in memory, written to disk."""

from __future__ import annotations

import hashlib
import json
from array import array
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError

# Rows up to this much JSON, across all of a step's tables, still travel in the
# context. Past it a table goes to disk and the function reads it row by row.
MAX_INLINE_TABLE_BYTES = 64 * 1024 * 1024
# Bounds the disk one step can use for its input tables.
MAX_STAGED_TABLE_BYTES = 8 * 1024 * 1024 * 1024

# Marker key: payload[STAGE_TABLE_KEY] = {"name", "rows", "bytes", "sha256"}.
# ``name`` is only ever looked up among the tables this run staged.
STAGE_TABLE_KEY = "_stage_table"


@dataclass(frozen=True)
class StagedTable:
    rows_path: Path
    offsets_path: Path
    size_bytes: int


class StagedTables:
    """The tables written to disk for one function run."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._tables: dict[str, StagedTable] = {}
        self._inline_bytes = 0
        self._staged_bytes = 0

    def __bool__(self) -> bool:
        return bool(self._tables)

    def get(self, name: Any) -> StagedTable | None:
        return self._tables.get(name) if isinstance(name, str) else None

    def payload(self, batches: Iterable[list[dict[str, Any]]]) -> dict[str, Any]:
        """Return the table's rows, or a marker for the file they were written to."""
        rows: list[dict[str, Any]] = []
        lines: list[bytes] = []
        held = 0
        remaining = iter(batches)
        for batch in remaining:
            for row in batch:
                line = json.dumps(row).encode("ascii") + b"\n"
                held += len(line)
                rows.append(row)
                lines.append(line)
            if self._inline_bytes + held > MAX_INLINE_TABLE_BYTES:
                rows.clear()
                return self._stage(lines, remaining)
        self._inline_bytes += held
        return {"rows": rows}

    def _stage(
        self, lines: list[bytes], remaining: Iterable[list[dict[str, Any]]]
    ) -> dict[str, Any]:
        name = f"table_{len(self._tables) + 1}"
        rows_path = self._directory / f"{name}.ndjson"
        offsets_path = self._directory / f"{name}.offsets"
        digest = hashlib.sha256()
        offsets = array("Q")
        size = 0
        with rows_path.open("wb") as handle:

            def write(line: bytes) -> None:
                nonlocal size
                if self._staged_bytes + size + len(line) > MAX_STAGED_TABLE_BYTES:
                    raise ManagedPipelineValidationError(
                        "this step's input tables hold more than "
                        f"{MAX_STAGED_TABLE_BYTES // 1024**3} GB. Give it a smaller table, "
                        "for example one that keeps only the columns and rows it uses."
                    )
                offsets.append(size)
                handle.write(line)
                digest.update(line)
                size += len(line)

            for line in lines:
                write(line)
            lines.clear()
            for batch in remaining:
                for row in batch:
                    write(json.dumps(row).encode("ascii") + b"\n")
        offsets_path.write_bytes(offsets.tobytes())
        self._staged_bytes += size
        self._tables[name] = StagedTable(rows_path, offsets_path, size)
        # The digest stands in for the rows wherever a step's inputs are
        # fingerprinted, so changed rows still read as changed inputs.
        return {
            STAGE_TABLE_KEY: {
                "name": name,
                "rows": len(offsets),
                "bytes": size,
                "sha256": digest.hexdigest(),
            }
        }
