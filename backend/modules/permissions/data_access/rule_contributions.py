"""Incremental per-rule contribution batches for the governance worker."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.contributions import ContributionSource
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements


def set_source_contributions(
    session: Session,
    project_id: uuid.UUID,
    *,
    source_kind: ContributionSource,
    source_id: uuid.UUID,
    contributions: Iterable[tuple[AssetKind, uuid.UUID, AccessRequirements | None]],
) -> int:
    """Change this source's contribution for the listed targets and leave its others.

    A `None` or open requirement withdraws the source from that target. Use this
    when one record changed; `replace_source_contributions` when the whole set did.
    """
    items = []
    for kind, target_id, requirements in contributions:
        tuple_id = (
            None
            if requirements is None or requirements.is_open
            else intern_requirements(session, project_id, requirements)
        )
        items.append(
            {
                "target_kind": kind.value,
                "target_id": str(target_id),
                "tuple_id": str(tuple_id) if tuple_id else None,
            }
        )
    if not items:
        return 0
    return session.execute(
        text(
            "SELECT lodge_set_access_contributions("
            ":project, :source_kind, :source_id, CAST(:items AS jsonb))"
        ),
        {
            "project": project_id,
            "source_kind": source_kind,
            "source_id": source_id,
            "items": json.dumps(items),
        },
    ).scalar_one()
