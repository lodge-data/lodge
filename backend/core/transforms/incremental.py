"""Incremental SQL transform runs over live tables.

A live pipeline gives a transform only the rows its input tables gained since
the transform last ran, and the transform appends its result to its output
table instead of replacing it. The SQL is unchanged: each input alias simply
names the new rows. Row-wise SQL (derived columns, filters, joins against
small reference inputs) therefore means the same thing in both modes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class IncrementalInputs:
    # The new rows of each input DataTable, by table id.
    rows: dict[uuid.UUID, pd.DataFrame]
    # Stable per window so a retried window appends nothing twice.
    idempotency_key: str

    def frame_for(self, datatable_id: uuid.UUID) -> pd.DataFrame | None:
        return self.rows.get(datatable_id)


__all__ = ["IncrementalInputs"]
