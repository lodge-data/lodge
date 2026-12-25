"""Asset-row extraction and restore helpers for snapshot backups."""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404 -- pg_restore is a trusted binary in the image
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session

from backend.config import settings
from backend.core.ops.backup.store import get_backup_store
from backend.core.ops.backup.validation import validate_backup_filename


@dataclass(frozen=True)
class AssetExtractResult:
    """Result of extracting a single asset row from a backup file."""

    found: bool
    table_name: str
    asset_id: uuid.UUID
    row_data: Optional[dict[str, object]]


def _parse_copy_block(
    pg_restore_output: str,
) -> tuple[list[str], list[list[str]]]:
    """Parse COPY ... FROM stdin block from pg_restore --data-only output."""
    columns: list[str] = []
    rows: list[list[str]] = []
    in_copy = False

    for line in pg_restore_output.splitlines():
        if not in_copy:
            if re.match(r"COPY\s+", line, re.IGNORECASE) and "FROM STDIN" in line.upper():
                m = re.search(r"\(([^)]+)\)", line)
                if m:
                    columns = [c.strip().strip('"') for c in m.group(1).split(",")]
                    in_copy = True
            continue
        if line == "\\.":
            break
        if line:
            rows.append(line.split("\t"))

    return columns, rows


_PG_NULL = "\\N"


def _coerce_column_value(col: sa.Column, raw: str) -> object:
    """Coerce a raw COPY string to the Python type expected by SQLAlchemy."""
    t = col.type
    if hasattr(t, "impl"):
        t = t.impl
    if isinstance(t, (sa.Boolean,)):
        return raw == "t" or raw == "true"
    if isinstance(t, sa.Integer):
        return int(raw)
    if isinstance(t, sa.Numeric):
        return float(raw)
    if isinstance(t, sa.DateTime):
        return datetime.fromisoformat(raw.replace(" ", "T"))
    if isinstance(t, sa.UUID) or getattr(t, "__visit_name__", "") == "uuid":
        return uuid.UUID(raw)
    if isinstance(t, (sa.JSON,)) or getattr(t, "__visit_name__", "") in ("json", "jsonb"):
        return json.loads(raw)
    return raw


def extract_asset_from_backup(
    filename: str,
    table_name: str,
    asset_id: uuid.UUID,
    model_class: Any,
) -> AssetExtractResult:
    """Extract a single asset row from a backup dump file."""
    validate_backup_filename(filename)

    from backend.modules.assets.registry import resolve_table_to_kind

    if resolve_table_to_kind(table_name) is None:
        raise ValueError(f"Unrecognised asset table name: {table_name!r}")

    asset_id_str = str(asset_id)

    with get_backup_store().local_path(filename) as path:
        try:
            result = subprocess.run(  # nosec B603 -- argv list, trusted binary
                [
                    settings.backup_pg_restore_bin,
                    "--data-only",
                    "--no-privileges",
                    "-t",
                    table_name,
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("pg_restore binary not found") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("pg_restore --data-only timed out after 60s") from exc

    if result.returncode != 0:
        stderr = (result.stderr or "").strip()[:500]
        raise RuntimeError(f"pg_restore --data-only failed: {stderr}")

    columns, rows = _parse_copy_block(result.stdout)
    if not columns:
        return AssetExtractResult(
            found=False, table_name=table_name, asset_id=asset_id, row_data=None
        )

    id_idx = next((i for i, c in enumerate(columns) if c == "id"), None)
    if id_idx is None:
        return AssetExtractResult(
            found=False, table_name=table_name, asset_id=asset_id, row_data=None
        )

    table_cols = {col.key: col for col in model_class.__table__.columns}

    for raw_row in rows:
        if len(raw_row) <= id_idx or raw_row[id_idx] != asset_id_str:
            continue
        row_data: dict[str, object] = {}
        for col_name, raw_val in zip(columns, raw_row):
            if raw_val == _PG_NULL:
                row_data[col_name] = None
            else:
                sa_col = table_cols.get(col_name)
                row_data[col_name] = (
                    _coerce_column_value(sa_col, raw_val) if sa_col is not None else raw_val
                )
        return AssetExtractResult(
            found=True, table_name=table_name, asset_id=asset_id, row_data=row_data
        )

    return AssetExtractResult(found=False, table_name=table_name, asset_id=asset_id, row_data=None)


def restore_asset_row(
    session: Session,
    model_class: Any,
    row_data: dict[str, object],
) -> None:
    """Upsert a single asset row extracted from a backup into the live DB."""
    table = model_class.__table__
    excluded_cols = {"created_at", "updated_at"}
    insert_cols = [c for c in table.columns if c.key in row_data and c.key not in excluded_cols]

    stmt = (
        pg_insert(table)
        .values({c.key: row_data[c.key] for c in insert_cols})
        .on_conflict_do_update(
            index_elements=["id"],
            set_={c.key: row_data[c.key] for c in insert_cols if c.key != "id"},
        )
    )
    session.execute(stmt)
    session.expire_all()
