"""Copy a complete data table through the governed table copy publisher."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.governor import CompleteCopyRefused
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import (
    COMPLETE_TABLE_REFUSED,
    evidence,
    source_or_404,
)
from backend.modules.library.transfers.copy_configuration import copy_name, record_copy
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_tuple_evidence,
)


def clone_datatable(
    session: Session,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    user: AuthUser,
    job_id: uuid.UUID,
    checkpoint: Callable[[], None],
) -> tuple[DataTable, frozenset[uuid.UUID]]:
    """Every row keeps its tuple and provenance; column requirements move with their columns.

    A viewer who cannot read every row and column is refused rather than given
    a smaller table. The copy derives from the source in lineage, so the
    source's whole-table requirements follow it as well.
    """
    kind = AssetKind.DATATABLE
    source = source_or_404(session, project_id, user, ItemRef(kind.value, source_id), copy=True)
    # Admission requires every column requirement; the receipt retains only the
    # whole-table requirement. Row and column requirements stay on the copy's
    # rows and columns, where the table copy publisher already placed them.
    evidence(session, project_id, ItemRef(kind.value, source_id), export=False)
    record = admitted_tuple_evidence(session, project_id, kind, source_id, "read", properties=())
    checkpoint()
    target_id = uuid.uuid4()
    try:
        target, _rows = copy_selected_table(
            session,
            source,
            user,
            display_name=copy_name(kind, source.display_name, target_id),
            progress=lambda _rows: checkpoint(),
            complete=True,
        )
    except CompleteCopyRefused as exc:
        raise HTTPException(403, COMPLETE_TABLE_REFUSED) from exc
    except PermissionError as exc:
        raise HTTPException(404, "Item not found") from exc
    record_copy(session, kind, source, target, user, job_id)
    return target, record
