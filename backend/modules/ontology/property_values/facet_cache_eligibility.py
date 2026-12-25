"""Admission for shared facet results counted across the whole project."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.modules.permissions.data_access.shared_reads import unrestricted_project_access
from backend.modules.permissions.disclosure import is_public_disclosure


def cache_eligible(
    session: Session,
    project_id: uuid.UUID,
    *,
    current_project_branch_id: uuid.UUID | None,
) -> bool:
    """Whether the caller may be served from the shared summary at all.

    The shared rows were counted by the trusted system over the whole project.
    Only a caller who can read every access tuple of the project (row-level
    security on the summary table asks the same question) sees that population.
    A public read must also honour the ``embed`` operation, which the shared
    rows were not counted under, so it always reads live.
    """

    if current_project_branch_id is not None or is_public_disclosure():
        return False
    return unrestricted_project_access(session, project_id)
