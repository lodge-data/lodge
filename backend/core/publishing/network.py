"""Freeze a network workspace (or legacy mapping) into a self-contained
JSON payload.

Two source-id flavors are accepted:

- A :class:`NetworkWorkspace` id (preferred, going forward). The
  workspace's ``source_type`` selects the freeze strategy:
  ``"mapping"`` reuses the mapping-backed path; ``"entities"`` snapshots
  the project's current entity graph.
- A :class:`NetworkMapping` id (legacy back-compat). Publications created
  before the workspace_id rollout stored ``source_id = mapping_id``; the
  adapter transparently falls back so those rows still re-publish and
  re-read correctly.

The payload carries a ``workspace`` metadata block + ``settings`` at
the top level — both paths capture the user-visible
view state (layout, filters, color/size encoders, etc.) the workspace
held at publish time. Without this, a published network could be
re-read for its data but not re-rendered with the filters/coloring
the author saw — defeating the citable-artifact goal.

Size guard: the shared publishing service caps JSONB payloads at 50MB
(:data:`backend.core.publishing.service.MAX_PAYLOAD_BYTES`). Large
networks can hit this. Mapping sources apply the existing :data:`MAX_ROWS`
cap from :mod:`backend.core.tables.ingestion.core` via
:func:`build_graph_from_tables`. Entity sources require a fresh persisted
network projection and publish a bounded reader-safe projection window;
they never compute a live full graph during publication.
"""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from sqlmodel import Session

from backend.core.network.mappings.core import (
    build_facets,
    build_graph_from_tables,
    resolve_tables,
)
from backend.core.network.projections import (
    load_network_graph_projection,
    load_projected_graph_window,
    network_graph_signature,
    projection_window_meta,
)
from backend.core.network.projections.gated_counts import gated_projection_counts
from backend.core.publishing.base import PublishAdapter
from backend.core.publishing.mapping_export import (
    RELEASE_EVIDENCE_KEY,
    open_exported_mapping_tables,
)
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_mappings import NetworkMapping

if TYPE_CHECKING:
    from backend.core.auth.base import AuthUser


def _workspace_block(workspace: Optional[NetworkWorkspace]) -> Optional[dict[str, Any]]:
    """Return the metadata block for a workspace, or ``None`` for the
    legacy NetworkMapping-id path that has no workspace.

    Captures everything a reader needs to re-render the publication
    with the same layout, filters, and visual encoders the author had
    on screen — that's the J04 promise. The adapter is the only place
    that touches ``settings_json`` (a free-form blob) so any future
    addition to the user-visible view state automatically flows into
    publications without per-field plumbing.

    ``settings_json`` is deep-copied because the payload may be
    mutated downstream (e.g. by frontends that hydrate it into client
    state). A shallow copy would let a mutation of a nested dict like
    ``layout.node_positions`` bleed back into the live workspace row
    via the SQLAlchemy ORM identity map.
    """
    if workspace is None:
        return None
    return {
        "id": str(workspace.id),
        "name": workspace.name,
        "description": workspace.description,
        "source_type": workspace.source_type,
        "settings_json": copy.deepcopy(workspace.settings_json or {}),
    }


# Entity-graph snapshot caps. These are API/payload window limits, not
# projection materialization limits; the underlying projection must already
# cover the full active entity graph revision.
_ENTITY_GRAPH_MAX_NODES = 5000
_ENTITY_GRAPH_MAX_EDGES = 20_000


class NetworkPublishAdapter(PublishAdapter):
    """PublishAdapter implementation for the ``network`` source type."""

    source_type: ClassVar[str] = "network"
    schema_version: ClassVar[int] = 1

    def build_snapshot(
        self,
        session: Session,
        source_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        source_version_id: uuid.UUID | None = None,
        actor: AuthUser | None = None,
    ) -> tuple[dict[str, Any], str]:
        if source_version_id is not None:
            # Network publication payload is computed on-the-fly from
            # NetworkMapping/NetworkWorkspace state — there's no
            # asset_versions row to rebuild from. Reject so callers
            # can't silently get live state when they asked for a pin.
            raise LookupError("Network workspace does not yet support source_version_id pinning")
        # Resolve as a workspace first (new path). Falling through to
        # the mapping lookup keeps back-compat with publications that
        # predate the workspace_id rollout.
        workspace = session.get(NetworkWorkspace, source_id)
        if workspace is not None:
            if workspace.project_id != project_id:
                raise LookupError(f"Network workspace {source_id} not found")
            if workspace.source_type == "mapping":
                if workspace.mapping_id is None:
                    raise LookupError(
                        f"Network workspace {source_id} is mapping-sourced but has no mapping bound"
                    )
                return self._snapshot_mapping(
                    session,
                    workspace.mapping_id,
                    project_id=project_id,
                    workspace=workspace,
                    actor=actor,
                )
            return self._snapshot_entities(
                session,
                project_id=project_id,
                workspace=workspace,
            )

        # Legacy: source_id names a NetworkMapping directly (pre-workspace
        # rollout). No workspace metadata in this path — the publication
        # carries the mapping's own display_name + filters only.
        return self._snapshot_mapping(
            session, source_id, project_id=project_id, workspace=None, actor=actor
        )

    def _snapshot_mapping(
        self,
        session: Session,
        mapping_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        workspace: Optional[NetworkWorkspace],
        actor: AuthUser | None,
    ) -> tuple[dict[str, Any], str]:
        mapping = session.get(NetworkMapping, mapping_id)
        if mapping is None or mapping.project_id != project_id:
            raise LookupError(f"Network mapping {mapping_id} not found")
        if actor is None:
            # The snapshot is an export of the tables' rows, admitted per person.
            raise ValueError("Publishing a mapping-backed network requires the publishing person")

        node_dt, edge_dt = resolve_tables(session, mapping)

        # Reuse the same graph SQL the HTTP /graph endpoint uses — no
        # filters, full row cap — over the rows and columns the publisher may
        # export. If the resulting payload exceeds MAX_PAYLOAD_BYTES the
        # service layer rejects with a clear error.
        with open_exported_mapping_tables(session, [node_dt, edge_dt], actor) as exported:
            graph = build_graph_from_tables(
                session,
                mapping,
                requested_filters=None,
                node_dt=node_dt,
                edge_dt=edge_dt,
                run=exported.run,
            )
            facets = build_facets(
                session, mapping, node_dt=node_dt, edge_dt=edge_dt, run=exported.run
            )

        # The workspace's settings_json is the layer the user
        # interacts with — layout positions, color/size encoders,
        # active filters. It overlays the mapping's own static
        # configuration. The payload captures both so a reader can re-render
        # the publication with the visual state the author had at
        # publish time. We pull the (already deep-copied) settings out
        # of the workspace block so the payload's two places that
        # mention settings stay mechanically in sync.
        workspace_block = _workspace_block(workspace)
        workspace_settings = workspace_block["settings_json"] if workspace_block else {}

        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "source_kind": "mapping",
            "workspace": workspace_block,
            "mapping": {
                "display_name": mapping.display_name,
                "node_id_col": mapping.node_id_col,
                "node_label_col": mapping.node_label_col,
                "edge_source_col": mapping.edge_source_col,
                "edge_target_col": mapping.edge_target_col,
                "edge_weight_col": mapping.edge_weight_col,
                "color_by_col": mapping.color_by_col,
                "size_by_col": mapping.size_by_col,
                "shape_by_col": mapping.shape_by_col,
                "filters": list(mapping.filters or []),
            },
            "settings": workspace_settings,
            "nodes": graph["nodes"],
            "edges": graph["edges"],
            "facets": facets,
            "stats": graph["stats"],
            RELEASE_EVIDENCE_KEY: exported.evidence(),
            "published_at": dt.datetime.now(tz=dt.timezone.utc).isoformat(),
        }
        display_name = workspace.name if workspace is not None else mapping.display_name
        return payload, display_name

    def _snapshot_entities(
        self,
        session: Session,
        *,
        project_id: uuid.UUID,
        workspace: NetworkWorkspace,
    ) -> tuple[dict[str, Any], str]:
        """Freeze the project's current entity graph into the same
        ``nodes + edges + stats`` shape a mapping-sourced payload uses.

        Callers render this via the same component tree — the ``source_kind``
        discriminator plus the missing ``mapping`` block tells the
        frontend to treat nodes as ontology entities (with ``entity_type``,
        ``mention_count``, ``metrics`` fields) rather than dataset rows.
        """
        projection = load_network_graph_projection(
            session,
            project_id=project_id,
            tenant_id=workspace.tenant_id,
        )
        if projection is None:
            raise ValueError("Entity network publication requires a fresh graph projection.")
        current_signature = network_graph_signature(
            session,
            project_id=project_id,
            tenant_id=workspace.tenant_id,
        )
        if projection.graph_signature != current_signature:
            raise ValueError("Entity network publication requires a fresh graph projection.")

        # Published entity networks may be consumed outside the live actor's
        # session. Freeze the broad reader-safe projection window: values above
        # viewer scope stay as explicit redaction sentinels, and the snapshot
        # uses persisted projection coordinates/ranks instead of live CPU graph
        # analytics.
        window = load_projected_graph_window(
            session,
            projection=projection,
            max_nodes=_ENTITY_GRAPH_MAX_NODES,
            max_edges=_ENTITY_GRAPH_MAX_EDGES,
            operation="export",
        )
        # Top-level ``settings`` mirrors workspace.settings_json — pull
        # it out of the already-built workspace block so the two stay
        # mechanically in sync rather than via convention.
        workspace_block = _workspace_block(workspace)
        # workspace is non-None here (entity path requires a workspace);
        # mypy doesn't see that, so guard the dereference defensively.
        settings = workspace_block["settings_json"] if workspace_block else {}
        published_counts = gated_projection_counts(
            session,
            projection,
            operation="export",
        )
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "source_kind": "entities",
            "workspace": workspace_block,
            "settings": settings,
            "nodes": window.nodes,
            "edges": window.edges,
            "stats": {
                # Gated at the same viewer set the window above is frozen to. A
                # published snapshot is read outside any session, so the raw
                # projection totals would travel with it permanently -- and the
                # window they describe already omits what a viewer may not see.
                "total_entities": published_counts.entities,
                "total_relationships": published_counts.relationships,
                "returned_nodes": len(window.nodes),
                "returned_edges": len(window.edges),
                "communities_detected": published_counts.communities,
                "type_counts": window.type_counts,
                "relationship_type_counts": window.relationship_type_counts,
                "graph_window": projection_window_meta(window),
                "graph_projection": {
                    "id": str(projection.id),
                    "status": "fresh",
                    "signature": projection.graph_signature,
                    "layout_algorithm": projection.layout_algorithm,
                    # No counts, matching ``projections.store.projection_meta``.
                    # This block sits eight lines below the gated totals above, in
                    # the same object, and is persisted into the publication
                    # payload permanently -- so the raw figures here would be
                    # differenced against those, which is the whole thing the
                    # gating exists to prevent. A hand-rolled copy of that meta is
                    # why scrubbing the shared helper did not reach it.
                    "updated_at": projection.updated_at.isoformat(),
                },
            },
            "published_at": dt.datetime.now(tz=dt.timezone.utc).isoformat(),
        }
        return payload, workspace.name
