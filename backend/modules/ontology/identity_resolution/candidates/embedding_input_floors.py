"""Enforce original canonical requirements captured at an actual candidate use."""

import uuid

from fastapi import HTTPException
from sqlalchemy import text

from backend.core.middleware.principal_context import get_access_principal
from backend.modules.permissions.data_access.record_admission import assert_governed


def require_input_floor(session, *, project_id, read_tuples, schema_markings=()) -> None:
    principal = get_access_principal()
    if principal is None:
        raise HTTPException(403, "The encoder result requires its current reader")
    try:
        required = sorted({uuid.UUID(str(value)) for value in read_tuples})
        markings = sorted({uuid.UUID(str(value)) for value in schema_markings})
    except (TypeError, ValueError):
        raise HTTPException(409, "The original encoder access evidence is invalid") from None
    if not required and not markings:
        return
    assert_governed(session)
    denied = session.execute(
        text("""
        SELECT EXISTS (
          SELECT 1 FROM unnest(CAST(:required AS uuid[])) needed(id)
          WHERE NOT EXISTS (
            SELECT 1 FROM principal_visible_tuples visible
            WHERE visible.project_id=:project AND visible.tuple_id=needed.id
              AND visible.principal_kind=:kind AND visible.principal_id=:principal
          )
        ) OR EXISTS (
          SELECT 1 FROM unnest(CAST(:markings AS uuid[])) needed(id)
          WHERE NOT EXISTS (
            SELECT 1 FROM lodge_principal_cleared_markings(CAST(:project AS uuid)) cleared(id)
            WHERE cleared.id=needed.id
          )
        )
    """),
        {
            "required": required,
            "markings": markings,
            "project": project_id,
            "kind": principal.kind,
            "principal": principal.principal_id,
        },
    ).scalar_one()
    if denied:
        raise HTTPException(403, "Original encoder input access has been withdrawn")
