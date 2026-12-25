"""Per-source access requirement contributions combined into each target's requirement.

Every source of restriction (a classification rule, a folder, a lineage edge, a
steward, a relationship rule) owns the contributions it writes and replaces them
as a set. The target's effective requirement is the combination of all its
contributions, so withdrawing one source never disturbs another.

Like the rest of the store, writes need the governance worker's privileged
transaction; the request role's policies refuse them.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements

ContributionSource = Literal["rule", "folder", "direct", "lineage", "relationship", "history"]


@dataclass(frozen=True)
class Contribution:
    """One source's requirement for one asset. `target_id` may be any physical copy."""

    target_kind: AssetKind
    target_id: uuid.UUID
    requirements: AccessRequirements


def replace_source_contributions(
    session: Session,
    project_id: uuid.UUID,
    *,
    source_kind: ContributionSource,
    source_id: uuid.UUID,
    contributions: Iterable[Contribution],
) -> int:
    """Make `contributions` the complete set this source contributes, then recompute.

    Open requirements contribute nothing. An empty set withdraws the source. Every
    target touched before or after is recomputed in the caller's transaction, which
    the caller commits together with its own change and audit evidence. Returns the
    number of targets recomputed.
    """
    items = []
    for contribution in contributions:
        if contribution.requirements.is_open:
            continue
        tuple_id = intern_requirements(session, project_id, contribution.requirements)
        items.append(
            {
                "target_kind": contribution.target_kind.value,
                "target_id": str(contribution.target_id),
                "tuple_id": str(tuple_id),
            }
        )
    return session.execute(
        text(
            "SELECT lodge_replace_access_contributions("
            ":project, :source_kind, :source_id, CAST(:items AS jsonb))"
        ),
        {
            "project": project_id,
            "source_kind": source_kind,
            "source_id": source_id,
            "items": json.dumps(items),
        },
    ).scalar_one()


def recompute_target(
    session: Session, project_id: uuid.UUID, kind: AssetKind, target_id: uuid.UUID
) -> uuid.UUID | None:
    """Re-derive one target's requirement from its contributions (for example after
    the target is created). Returns the effective tuple id, or None when open."""
    return session.execute(
        text("SELECT lodge_recompute_access_requirement(:project, :kind, :target)"),
        {"project": project_id, "kind": kind.value, "target": target_id},
    ).scalar_one()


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
