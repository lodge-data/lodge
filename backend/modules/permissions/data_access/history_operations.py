"""Additional operation admission for an already readable saved asset version."""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rules import AccessOperation


def history_operation_denied(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    operation: AccessOperation,
) -> bool:
    """Check current and retained requirements after the governed history reader.

    The asset identity must come from the saved record just loaded, rather than
    an independent request argument. Saved payloads retain the strongest field
    and record requirements because their content is disclosed as a whole.
    """
    return bool(
        session.scalar(
            text("SELECT lodge_history_operation_denied(:project,:kind,:asset,:operation)"),
            {"project": project_id, "kind": kind.value, "asset": asset_id, "operation": operation},
        )
    )
