"""Public transform lineage facade."""

from __future__ import annotations

from backend.core.transforms.lineage.emitters import (
    emit_transform_granular_lineage,
    emit_transform_lineage,
)
from backend.core.transforms.lineage.finalize import finalize_transform_run
from backend.core.transforms.lineage.sidecar import split_output_lineage_sidecar
from backend.core.transforms.lineage.types import OUTPUT_LINEAGE_COLUMN, OutputCellLineage
from backend.modules.lineage.service import record_edge

__all__ = [
    "OUTPUT_LINEAGE_COLUMN",
    "OutputCellLineage",
    "emit_transform_granular_lineage",
    "emit_transform_lineage",
    "finalize_transform_run",
    "record_edge",
    "split_output_lineage_sidecar",
]
