"""Persisted read model for ontology network graph rendering."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class NetworkGraphProjection(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Per-project graph projection metadata.

    Node and edge projection rows live in child tables so graph windows
    can be loaded by indexed rank instead of deserializing one giant
    project-level document.
    """

    __tablename__ = "network_graph_projections"
    __table_args__ = (
        Index(
            "ix_network_graph_projections_tenant_project_updated",
            "tenant_id",
            "project_id",
            "updated_at",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    graph_signature: str = Field(max_length=128, index=True)
    layout_algorithm: str = Field(max_length=80)
    node_count: int = Field(default=0)
    edge_count: int = Field(default=0)
    community_count: int = Field(default=0)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # Geographic placement is its own freshness gate with its own inputs, kept
    # separate from graph_signature on purpose: a pure placement edit (a
    # corrected latitude, a new binding) must invalidate the map without
    # forcing a full force-layout re-materialization, and unrelated entity
    # churn must not re-run the placement pass for nothing.
    geo_placement_signature: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    # Bumped when the placement LOGIC changes, so a fix to coordinate
    # resolution invalidates every projection without touching any data.
    geo_placement_version: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    # Projected nodes carrying geo_x/geo_y, and projected nodes whose entity
    # has a binding but no usable coordinate. The second is reported in pane
    # chrome: an unplaceable count that nobody can see is a silent wrong map.
    geo_node_count: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    geo_unplaceable_count: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )


class NetworkGraphProjectionNode(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Projected metrics and coordinates for one entity node."""

    __tablename__ = "network_graph_projection_nodes"
    __table_args__ = (
        Index(
            "uq_network_graph_projection_nodes_projection_entity",
            "projection_id",
            "entity_id",
            unique=True,
        ),
        Index(
            "ix_network_graph_projection_nodes_projection_lod",
            "projection_id",
            "lod_rank",
        ),
        # Access changes of an entity reach the nodes projected from it.
        Index("ix_network_graph_projection_nodes_entity", "entity_id"),
        # Viewport-windowed rendering filters nodes by a projection-scoped
        # x/y bounding box (then orders by lod_rank). See migration 0320.
        Index(
            "ix_network_graph_projection_nodes_projection_spatial",
            "projection_id",
            "x",
            "y",
        ),
        # The geographic coordinate space is a second set of coordinates on the
        # same node row, so it gets the same pair of access paths the force
        # layout has. This one mirrors ..._projection_spatial exactly, so the
        # node-first lnglat window has no new query shape. Partial, because a
        # project where only facilities are bound leaves most nodes unplaced.
        Index(
            "ix_network_graph_projection_nodes_projection_geo",
            "projection_id",
            "geo_x",
            "geo_y",
            postgresql_where=text("geo_x IS NOT NULL"),
        ),
        # Serves the (geo_lod_rank, lod_rank) ordering the geographic window
        # applies after the bbox filter.
        Index(
            "ix_network_graph_projection_nodes_projection_geo_rank",
            "projection_id",
            "geo_lod_rank",
            postgresql_where=text("geo_x IS NOT NULL"),
        ),
    )

    projection_id: uuid.UUID
    entity_id: uuid.UUID
    # The owning project of a node that belongs to another project of the tenant
    # (a link's foreign endpoint, one hop out); NULL is the projection's project.
    entity_project_id: Optional[uuid.UUID] = Field(default=None)
    x: float = Field(sa_column=Column(Float, nullable=False))
    y: float = Field(sa_column=Column(Float, nullable=False))
    degree: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    pagerank: float = Field(default=0.0, sa_column=Column(Float, nullable=False))
    betweenness: float = Field(default=0.0, sa_column=Column(Float, nullable=False))
    community: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    lod_rank: int = Field(sa_column=Column(Integer, nullable=False))
    # Longitude/latitude in the geographic coordinate space. NULL means this
    # node has no placement and is excluded from every geographic query by the
    # `geo_x IS NOT NULL` predicate -- never rendered at (0, 0).
    geo_x: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    geo_y: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    # Height of the ground under this node, in metres above sea level, copied
    # from the placement that produced geo_x/geo_y. The render read model's
    # third coordinate: deck.gl otherwise draws every mark on one plane at the
    # terrain height under the camera CENTRE, which over 174 m of relief is
    # 34.5 px of error on screen.
    #
    # NULL IS ITS OWN VALUE HERE, distinct from geo_x being NULL. A node with
    # geo_x NULL is unplaced and drawn nowhere; a node with geo_x set and geo_z
    # NULL is placed and its ground height is unknown, which is the ordinary
    # state of a deployment with no terrain source. It packs as NaN rather than
    # 0 for the reason the placement column states: zero is a real elevation.
    geo_z: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    # Geographic sampling rank. ``lod_rank`` and ``community`` use the
    # component_stable_v1 contract: deterministic row-local labels, never
    # dense global ranks. This keeps an unrelated graph change from rewriting
    # this node's ordering/group label; geographic placement may derive its
    # own cell-local rank independently.
    geo_lod_rank: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=True),
    )


class NetworkGraphProjectionEdge(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Projected render rank and community metadata for one relationship edge."""

    __tablename__ = "network_graph_projection_edges"
    __table_args__ = (
        Index(
            "ix_network_graph_projection_edges_projection_lod",
            "projection_id",
            "lod_rank",
        ),
        Index(
            "ix_network_graph_projection_edges_projection_from_lod",
            "projection_id",
            "from_entity_id",
            "lod_rank",
        ),
        Index(
            "ix_network_graph_projection_edges_projection_to_lod",
            "projection_id",
            "to_entity_id",
            "lod_rank",
        ),
        # Access changes of a relationship reach the edges derived from it.
        Index("ix_network_graph_projection_edges_relationship", "relationship_id"),
    )

    projection_id: uuid.UUID
    relationship_id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    # Copied from the relationship by lodge_projection_edge_access_guard; NULL
    # when that endpoint belongs to the projection's own project.
    from_entity_project_id: Optional[uuid.UUID] = Field(default=None)
    to_entity_project_id: Optional[uuid.UUID] = Field(default=None)
    relationship_type: str = Field(sa_column=Column(String(length=64), nullable=False))
    lod_rank: int = Field(sa_column=Column(Integer, nullable=False))
    source_community: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    target_community: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    intra_community: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False),
    )
    # 0 = model-inferred, 1 = source-backed. The distinction the geographic
    # pane exists to draw is model inference vs everything traceable, so a
    # tabular join-derived link and a human's manual assertion are both 1:
    # there is a cell or a review record you can go look at. Only an edge that
    # carries the proposer's `_inferred` marker AND has no corroborating
    # contribution from any non-inference projector is 0.
    #
    # Default 0. Every real write sets the column explicitly from the single
    # predicate the 0406 backfill also uses, so the default only ever speaks
    # for a writer that omitted it -- and the conservative thing for an
    # unknown link to say is "model-inferred". 1 means a human or a cell can
    # be pointed at, and an omission is not evidence of one; on a map of
    # physical dependencies, over-claiming corroboration is the error that
    # gets acted on. Changed from 1 in migration 0408.
    evidence_class: int = Field(
        default=0,
        sa_column=Column(SmallInteger, nullable=False, server_default="0"),
    )


class NetworkGraphProjectionRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    graph_signature: str
    layout_algorithm: str
    node_count: int
    edge_count: int
    community_count: int
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
