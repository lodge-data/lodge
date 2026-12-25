"""Opaque project source fingerprints shared by every network graph viewer.

Source freshness is independent of record visibility. Counts and timestamps
remain inside the database; callers receive only a project/branch-bound digest.
Geographic placement has separate inputs, so moving a coordinate does not
invalidate the relational layout.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.network.projections.access_freshness import source_signature
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.active_revision_access import active_entity_graph_revision

NETWORK_GRAPH_GEO_PLACEMENT_VERSION = 2


def _active_graph_revision(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> EntityGraphRevision | None:
    revision = active_entity_graph_revision(session, project_id=project_id)
    if revision is None or revision.tenant_id != tenant_id:
        return None
    return revision


def _active_graph_revision_token(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> str | None:
    revision = _active_graph_revision(session, project_id=project_id, tenant_id=tenant_id)
    return str(revision.id) if revision is not None else None


def network_graph_signature(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> str:
    return source_signature(session, project_id, tenant_id, current_project_branch_id(), "graph")


def network_graph_structural_signature(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> str:
    return source_signature(
        session, project_id, tenant_id, current_project_branch_id(), "structural"
    )


def network_geo_placement_signature(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
) -> str:
    return source_signature(
        session,
        project_id,
        tenant_id,
        project_branch_id,
        "geo",
        NETWORK_GRAPH_GEO_PLACEMENT_VERSION,
    )


__all__ = [
    "NETWORK_GRAPH_GEO_PLACEMENT_VERSION",
    "network_geo_placement_signature",
    "network_graph_signature",
    "network_graph_structural_signature",
]
