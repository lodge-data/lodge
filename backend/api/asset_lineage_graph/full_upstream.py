"""Complete upstream lineage: every hop from an asset back to its original sources.

The bounded walker in ``edges`` reads one frontier per round trip and stops at
a depth, node, edge or time cap. Provenance must never stop early, so this walk
has no cap. It resolves the whole upstream closure in a single recursive SQL
statement: ``UNION`` discards every asset already reached, which is the cycle
protection, and the closure is finite because each asset enters it once.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import col, select

from backend.api.asset_lineage.graph_types import (
    AssetLevelLineageEdge,
    AssetLevelLineageResult,
)
from backend.api.asset_lineage_graph.edges import (
    edge_tenant_match,
    grouped_edge_aggregates,
    policy_taint_flag,
)
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility_arms import main_arm_clauses_resolved
from backend.models.assets.edges import AssetEdge
from backend.modules.assets import AssetKind
from backend.modules.lineage import LineageNode
from backend.modules.lineage.service.traversal import _tenant_filter as tenant_filter

Ref = tuple[AssetKind, uuid.UUID]
GroupKey = tuple[str, uuid.UUID, str, uuid.UUID, str]

_GROUP_COLUMNS = ("upstream_kind", "upstream_id", "downstream_kind", "downstream_id", "edge_type")
_AGGREGATED_COLUMNS = ("id", "locator", "downstream_locator")


@dataclass(frozen=True)
class _EdgeGroup:
    edge_count: int
    has_locator_provenance: bool
    sample_id: str


def _feeding_edges(
    reach: Any, scope: list[Any] | None, tenant_id: uuid.UUID | None, columns: tuple[str, ...]
) -> Any:
    """The visible edges into one reached asset, as a ``LATERAL`` read.

    The asset is a correlation inside each owner arm, so every arm seeks the
    downstream index. Joining the reached set to a ``UNION ALL`` of the arms
    instead hashes the tenant's whole edge table on every recursion step.
    ``scope`` is Main's owner arms, or ``None`` under a selected branch.
    """

    feeds = (
        col(AssetEdge.downstream_kind) == reach.c.kind,
        col(AssetEdge.downstream_id) == reach.c.id,
    )
    picked: list[Any] = [col(getattr(AssetEdge, name)) for name in columns]
    if "id" in columns:
        # One flag per edge, not the metadata document, so grouping sorts
        # narrow rows in memory.
        picked.append(policy_taint_flag(col(AssetEdge.edge_metadata)).label("policy_taint"))
    if scope is None:
        return tenant_filter(select(*picked).where(*feeds), tenant_id).lateral("feeding")
    tenant_match = edge_tenant_match(tenant_id)
    arms = [select(*picked).where(tenant_match, arm, *feeds) for arm in scope]
    return sa.union_all(*arms).lateral("feeding")


def _closure_edge_groups(
    session, *, seeds: set[Ref], tenant_id: uuid.UUID | None
) -> dict[GroupKey, _EdgeGroup]:
    """Every grouped edge feeding ``seeds``, transitively, in one statement."""

    seed_rows = sa.values(
        sa.column("kind", sa.String),
        sa.column("id", PG_UUID(as_uuid=True)),
        name="seed",
    ).data(sorted((kind.value, asset_id) for kind, asset_id in seeds))
    scope = (
        None
        if current_project_branch_id() is not None
        else main_arm_clauses_resolved(session, AssetEdge)
    )
    reach = select(seed_rows.c.kind, seed_rows.c.id).cte("reach", recursive=True)
    step = _feeding_edges(reach, scope, tenant_id, ("upstream_kind", "upstream_id"))
    # UNION, not UNION ALL: a re-reached asset adds no row, so cycles end.
    reach = reach.union(
        select(step.c.upstream_kind, step.c.upstream_id).select_from(reach.join(step, sa.true()))
    )

    feeding = _feeding_edges(reach, scope, tenant_id, _GROUP_COLUMNS + _AGGREGATED_COLUMNS)
    group_cols = [feeding.c[name] for name in _GROUP_COLUMNS]
    stmt = (
        select(  # type: ignore[call-overload]
            *group_cols,
            *grouped_edge_aggregates(
                edge_id=feeding.c.id,
                locator=feeding.c.locator,
                downstream_locator=feeding.c.downstream_locator,
                policy_taint=feeding.c.policy_taint,
            ),
        )
        .select_from(reach.join(feeding, sa.true()))
        .group_by(*group_cols)
        # Both reads already carry the tenant and branch scope in every arm.
        .execution_options(include_all_project_branches=True)
    )
    return {
        (
            row.upstream_kind,
            row.upstream_id,
            row.downstream_kind,
            row.downstream_id,
            row.edge_type,
        ): _EdgeGroup(
            edge_count=int(row.edge_count),
            has_locator_provenance=bool(row.has_locator_provenance),
            sample_id=str(row.granular_edge_sample_id),
        )
        for row in session.execute(stmt).all()
    }


def _retained_members(
    session, *, entity_ids: set[uuid.UUID], tenant_id: uuid.UUID | None
) -> dict[uuid.UUID, uuid.UUID]:
    """Map each retained source record to the entity in the chain it merged into.

    A merged entity keeps its evidence edges on the source records it absorbed,
    so an entity met mid-chain is only fully walked once those are walked too.
    """

    if not entity_ids:
        return {}
    from backend.modules.ontology.timeseries.resolution_sources import source_owners

    members: dict[uuid.UUID, uuid.UUID] = {}
    owners = source_owners(session, entity_ids=sorted(entity_ids), tenant_id=tenant_id)
    for source_id, owner_ids in owners.items():
        for owner_id in sorted(owner_ids):
            if owner_id != source_id and owner_id in entity_ids:
                members.setdefault(source_id, owner_id)
                break
    return members


def _ref(kind: str, ref_id: uuid.UUID) -> Ref | None:
    """The asset an edge endpoint names, or ``None`` for a kind lineage does not show."""

    try:
        return AssetKind(kind), ref_id
    except ValueError:
        return None


def _canonical(ref: Ref, merged_into: dict[Ref, Ref]) -> Ref:
    seen: set[Ref] = set()
    while ref in merged_into and ref not in seen:
        seen.add(ref)
        ref = merged_into[ref]
    return ref


def _hop_depths(origin: Ref, edges: list[AssetLevelLineageEdge]) -> dict[Ref, int]:
    """Fewest hops from the origin to each upstream asset."""

    feeders: dict[Ref, list[Ref]] = defaultdict(list)
    for edge in edges:
        feeders[(edge.downstream_kind, edge.downstream_id)].append(
            (edge.upstream_kind, edge.upstream_id)
        )
    depths = {origin: 0}
    queue = deque([origin])
    while queue:
        ref = queue.popleft()
        for upstream in feeders.get(ref, ()):
            if upstream not in depths:
                depths[upstream] = depths[ref] + 1
                queue.append(upstream)
    return depths


def walk_full_upstream(
    session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    equivalent_entity_ids: set[uuid.UUID] | None = None,
) -> AssetLevelLineageResult:
    """Walk every upstream hop from an asset to its original sources."""

    started = time.monotonic()
    origin: Ref = (asset_kind, asset_id)
    merged_into: dict[Ref, Ref] = {
        (AssetKind.ENTITY, member): origin
        for member in equivalent_entity_ids or ()
        if member != asset_id
    }
    groups: dict[GroupKey, _EdgeGroup] = {}
    walked: set[Ref] = set()
    looked_up: set[uuid.UUID] = {asset_id, *(member for _, member in merged_into)}
    seeds: set[Ref] = {origin, *merged_into}
    # Each pass walks only seeds no earlier pass reached; a member enters
    # ``merged_into`` once, so the loop ends.
    while seeds:
        walked |= seeds
        found = _closure_edge_groups(session, seeds=seeds, tenant_id=tenant_id)
        groups.update(found)
        reached = {ref for key in found if (ref := _ref(key[0], key[1])) is not None}
        walked |= reached
        chain_entities = {
            ref_id for kind, ref_id in reached if kind is AssetKind.ENTITY
        } - looked_up
        looked_up |= chain_entities
        members = _retained_members(session, entity_ids=chain_entities, tenant_id=tenant_id)
        seeds = set()
        for member_id, owner_id in members.items():
            member: Ref = (AssetKind.ENTITY, member_id)
            if member in merged_into:
                continue
            merged_into[member] = (AssetKind.ENTITY, owner_id)
            looked_up.add(member_id)
            if member not in walked:
                seeds.add(member)

    merged: dict[tuple[Ref, Ref, str], _EdgeGroup] = {}
    for (up_kind, up_id, down_kind, down_id, edge_type), group in groups.items():
        upstream_ref, downstream_ref = _ref(up_kind, up_id), _ref(down_kind, down_id)
        if upstream_ref is None or downstream_ref is None:
            continue
        upstream = _canonical(upstream_ref, merged_into)
        downstream = _canonical(downstream_ref, merged_into)
        if upstream == downstream:
            continue
        key = (upstream, downstream, edge_type)
        prior = merged.get(key)
        merged[key] = (
            group
            if prior is None
            else _EdgeGroup(
                edge_count=prior.edge_count + group.edge_count,
                has_locator_provenance=prior.has_locator_provenance or group.has_locator_provenance,
                sample_id=min(prior.sample_id, group.sample_id),
            )
        )

    edges = [
        AssetLevelLineageEdge(
            id=uuid.UUID(group.sample_id),
            upstream_kind=upstream[0],
            upstream_id=upstream[1],
            downstream_kind=downstream[0],
            downstream_id=downstream[1],
            edge_type=edge_type,
            edge_count=group.edge_count,
            has_locator_provenance=group.has_locator_provenance,
            granular_edge_sample_id=uuid.UUID(group.sample_id),
        )
        for (upstream, downstream, edge_type), group in merged.items()
    ]
    depths = _hop_depths(origin, edges)
    # A merged record's own edges may join the chain through an asset the
    # origin does not reach; only links on the origin's chain are returned.
    edges = [edge for edge in edges if (edge.downstream_kind, edge.downstream_id) in depths]
    edges.sort(
        key=lambda edge: (
            depths[(edge.downstream_kind, edge.downstream_id)],
            edge.downstream_kind.value,
            str(edge.downstream_id),
            edge.upstream_kind.value,
            str(edge.upstream_id),
            edge.edge_type,
        )
    )
    nodes = [
        LineageNode(kind=kind, id=ref_id, depth=depth)
        for (kind, ref_id), depth in sorted(
            depths.items(), key=lambda item: (item[1], item[0][0].value, str(item[0][1]))
        )
    ]
    return AssetLevelLineageResult(
        origin=nodes[0],
        nodes=nodes,
        edges=edges,
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )
