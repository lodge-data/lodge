"""Schemas and constants for data table routes."""

from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel

ALLOWED_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls"}


class TableUploadJobResponse(BaseModel):
    """The async-enqueue response shape. Clients poll /jobs/{job_id}
    until status is ``complete`` or ``failed``; on success
    ``result_details.datatable_id`` is the new row.

    ``deduped`` is set when a same-content-hash live DataTable already
    exists in the project; in that case ``existing_table_id`` is the
    row the upload coalesced onto and the worker is NOT enqueued. The
    UI uses these to skip the progress modal and route straight to the
    detail page."""

    job_id: Optional[uuid.UUID] = None
    status: str
    deduped: bool = False
    existing_table_id: Optional[uuid.UUID] = None
