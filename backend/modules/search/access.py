"""Project-access enumeration adapter for the search service.

Search uses the canonical project-access helper and then pushes the resulting
project ids into OpenSearch as a ``terms`` filter. Keep this module thin: the
blessed effective-role logic lives in :mod:`backend.core.auth.project_access`.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session

from backend.core.auth.project_access import visible_project_ids


def accessible_project_ids(
    session: Session,
    user_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> set[uuid.UUID]:
    """Every project_id the user can reach via owner / direct / group role."""
    return visible_project_ids(session, user_id, tenant_id=tenant_id)


__all__ = ["accessible_project_ids"]
