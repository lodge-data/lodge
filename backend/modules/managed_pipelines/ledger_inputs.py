"""Complete, readable property inputs for pipeline ledger reconciliation."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.ontology.record_rendering import render_entities
from backend.modules.permissions.data_access.record_admission import assert_governed


def readable_ledger_rows(
    session: Session,
    project_id: uuid.UUID,
    entities: Sequence[Any],
    names: Collection[str],
) -> list[dict[str, Any]]:
    """Refuse hidden inputs before computing counts or totals from absent values."""
    assert_governed(session)
    rendered: list[dict[str, Any]] = []
    try:
        with session.begin_nested():
            for start in range(0, len(entities), 250):
                batch = entities[start : start + 250]
                session.execute(
                    text(
                        "SELECT wanted,ARRAY(SELECT lodge_admitted_tuple_evidence("
                        ":project,'entity',wanted,'read',CAST(:names AS text[]))) "
                        "FROM unnest(CAST(:ids AS uuid[])) wanted"
                    ),
                    {"project": project_id, "ids": [row.id for row in batch], "names": list(names)},
                ).all()
                rendered.extend(render_entities(session, project_id, batch))
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != "42501":
            raise
        raise ManagedPipelineValidationError("The ledger includes values you cannot read") from None
    return rendered
