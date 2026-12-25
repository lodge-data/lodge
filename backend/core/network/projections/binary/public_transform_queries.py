"""SQL used only while writing public graph labels."""

from __future__ import annotations

import uuid

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.network.projections.binary.queries import (
    _OPEN_ENTITY_PREDICATE,
    node_render_order,
)
from backend.core.network.projections.profile_labels import (
    projection_profile_label_join_sql,
)

_LABELS_SQL_SOURCE = f"""
    SELECT
        pn.entity_id,
        COALESCE(NULLIF(ep.display_name, ''), e.canonical_name) AS canonical_name
    FROM network_graph_projection_nodes pn
    JOIN entities e ON e.id = pn.entity_id
{projection_profile_label_join_sql(open_only=True)}
    WHERE pn.projection_id = :projection_id
      AND e.archived_at IS NULL
      {_OPEN_ENTITY_PREDICATE}
    ORDER BY {node_render_order("pn.")}
"""


def full_projection_node_labels_sql():
    """Select public labels for exactly the nodes the packed source contains.

    The node filter and the ordering match the packed node read: the packed
    node index is ``row_number()`` over ``node_render_order``, and labels are
    written positionally against it.
    """

    return text(_LABELS_SQL_SOURCE).bindparams(
        bindparam("projection_id", type_=PG_UUID(as_uuid=True))
    )


# Answered from the partial index whose entries exist only for nodes of another project.
_FOREIGN_NODES_SQL = text(
    "SELECT EXISTS (SELECT 1 FROM network_graph_projection_nodes "
    "WHERE projection_id = :projection_id AND entity_project_id IS NOT NULL)"
)


class ForeignProjectionError(ValueError):
    """A public artifact was requested for a projection holding another project's nodes."""


def refuse_foreign_projection(session: Session, projection_id: uuid.UUID) -> None:
    """Refuse a public artifact of a projection that holds another project's nodes.

    A public artifact is shared by every visitor and cannot follow the other
    project's access. Every cross-project edge of a projection has its foreign
    endpoint among the projection's nodes, so the node probe covers the edges.
    """

    if session.execute(_FOREIGN_NODES_SQL, {"projection_id": projection_id}).scalar_one():
        raise ForeignProjectionError(
            "Public graph artifacts are unavailable for a graph that includes records "
            "of another project."
        )


__all__ = [
    "ForeignProjectionError",
    "full_projection_node_labels_sql",
    "refuse_foreign_projection",
]
