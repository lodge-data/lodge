"""The ``DataTable.producer_kind`` values that more than one module reads."""

from __future__ import annotations

#: Tables a person uploaded: by ``POST /api/tables/upload`` or by promoting a
#: Library file. A newer upload of the same file replaces their rows, and
#: their rows come from the file, not from a step above them.
UPLOAD_PRODUCER_KIND = "upload"

__all__ = ["UPLOAD_PRODUCER_KIND"]
