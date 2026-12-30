"""Content fingerprint of a snapshot, so an identical re-commit can be skipped.

A connector re-sync or a pipeline transform rewrites every row of its table on
each run. When the rows have not changed, a new snapshot transaction still
moved the table's live transaction, which marked every mapping on it stale,
re-dispatched them, and had them contend for the table's storage lock. The
fingerprint lets ``commit_snapshot`` see that the incoming rows equal the head
snapshot and keep the head instead.

``__row_id`` values are left out: ingest mints a fresh one per row on every
write. Its presence and schema still count, so adding row identities to an
older table persists them. Every other column, including complete source-row
references, is part of the content. Repairing missing provenance or changing
which inputs support an unchanged value must produce a new snapshot.

Each column contributes its dtype, its null mask and its values. Object
columns hash every cell with its Python type, so an empty cell, the text
"None", the number 1 and the text "1" all stay distinct.
"""

from __future__ import annotations

import hashlib
import json

import pandas as pd

from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN


def typed_cell(value: object) -> str:
    """A cell with its type, so None, "None", 1 and "1" all differ."""

    return f"{type(value).__name__}:{value!r}"


# Object cells are rendered as text to be hashed. A slice at a time, so a long
# column's text is never all held; each cell hashes the same either way.
_HASH_SLICE_ROWS = 50_000


def _column_digest(series: pd.Series) -> bytes:
    parts = [str(series.dtype).encode(), series.isna().to_numpy().tobytes()]
    if series.dtype != object:
        parts.append(pd.util.hash_pandas_object(series, index=False).to_numpy().tobytes())
        return b"".join(parts)
    for start in range(0, len(series), _HASH_SLICE_ROWS):
        cells = series.iloc[start : start + _HASH_SLICE_ROWS].map(typed_cell)
        parts.append(pd.util.hash_pandas_object(cells, index=False).to_numpy().tobytes())
    return b"".join(parts)


def snapshot_fingerprint(df: pd.DataFrame, schema_snapshot: list[dict]) -> str:
    """Hex SHA-256 of the full declared schema plus the rows, in order.

    Only generated ``__row_id`` values are ignored, not their column or schema.
    """
    columns = list(df.columns)
    # The whole declared schema: types, markings and access floors are part of
    # what a snapshot is, so a schema-only change still commits.
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            [schema_snapshot, [str(column) for column in columns], len(df)],
            sort_keys=True,
            default=str,
        ).encode()
    )
    for column in columns:
        if column == INTERNAL_ROW_ID_COLUMN:
            continue
        digest.update(_column_digest(df[column]))
    return digest.hexdigest()


__all__ = ["snapshot_fingerprint"]
