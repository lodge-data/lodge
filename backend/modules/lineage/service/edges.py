"""Lineage edge write helpers."""

from __future__ import annotations

import uuid
from typing import Any, Optional, cast

from sqlalchemy import JSON, delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.assets.edges import (
    EMITTER_KIND_AGENT,
    EMITTER_KIND_USER_DIRECT,
    AssetEdge,
    EmitterEnvelope,
)
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.service.tenant_scope import require_lineage_tenant_id
from backend.modules.provenance import (
    attach_provenance_envelope,
    build_provenance_envelope,
    provenance_asset_ref,
)

_DEDUP_KEYS = [
    "tenant_id",
    "project_branch_id",
    "upstream_kind",
    "upstream_id",
    "downstream_kind",
    "downstream_id",
    "edge_type",
    "locator",
    "downstream_locator",
]
_JSON_DEDUP_KEYS = {"locator", "downstream_locator"}


def _dedup_key_predicates(values: dict[str, Any]) -> list[Any]:
    """Match one edge on the unique key, in a form its btree index can serve.

    ``IS NOT DISTINCT FROM`` is not indexable: on a large edge table the
    read-back after a conflicting insert fell back to a parallel scan that took
    seconds on every materialization. ``=`` for values and ``IS NULL`` for
    SQL NULLs select the same row. The JSON locators store absence as JSON
    ``null``, never SQL NULL, so they always compare with ``=``.
    """

    predicates: list[Any] = []
    for key in _DEDUP_KEYS:
        column = col(getattr(AssetEdge, key))
        value = values[key]
        if key in _JSON_DEDUP_KEYS:
            predicates.append(column == (JSON.NULL if value is None else value))
        elif value is None:
            predicates.append(column.is_(None))
        else:
            predicates.append(column == value)
    return predicates


# Metadata keys we reserve for the emitter envelope's metadata-side
# fields. Centralized here so any reader that wants to extract them
# from ``edge_metadata`` doesn't have to remember the names by hand.
EMITTER_METADATA_KEY_TOOL_NAME = "emitter_tool_name"
EMITTER_METADATA_KEY_TURN_INDEX = "emitter_turn_index"
EMITTER_METADATA_KEY_RUN_ID = "emitter_run_id"

# Shared default envelope. ``EmitterEnvelope`` is a frozen dataclass
# so this single instance is safely reused across every legacy
# (``emitter=None``) call instead of allocating per call. The
# ``extra`` dict is created once by the default_factory and never
# mutated by ``record_edge`` (we only ``.update`` *into* a fresh
# dict, never out of this one).
_DEFAULT_EMITTER: EmitterEnvelope = EmitterEnvelope()


class EdgeEndpointNotVisible(ValueError):
    """An end of the edge does not exist, or this transaction cannot read it."""


def _scope_from_asset(
    session: Session,
    kind: AssetKind,
    asset_id: uuid.UUID,
    emitter: EmitterEnvelope,
) -> tuple[bool, uuid.UUID | None, uuid.UUID | None]:
    model = model_for(kind)
    asset = visible_scoped_row_or_none(session, model, asset_id)
    if (
        asset is None
        and kind == AssetKind.CONVERSATION
        and emitter.conversation_id == asset_id
        and emitter.user_id is not None
    ):
        # Conversations follow the user across project branches. A Main write
        # may therefore cite the active conversation while its rehome is still
        # settling. Permit only the emitter's own conversation; arbitrary
        # cross-branch conversation lookup would violate user isolation.
        asset = session.exec(
            select(Conversation)
            .where(Conversation.id == asset_id)
            .where(Conversation.user_id == emitter.user_id)
            .execution_options(include_all_project_branches=True)
        ).first()
    if asset is None:
        return False, None, None
    if isinstance(asset, Project):
        return True, asset.id, asset.tenant_id
    project_id = getattr(asset, "project_id", None)
    if project_id is None:
        return False, None, None
    project = session.get(Project, project_id)
    if project is None:
        return False, None, None
    return True, project.id, project.tenant_id


def _resolve_edge_tenant_id(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    upstream_kind: AssetKind,
    upstream_id: uuid.UUID,
    downstream_kind: AssetKind,
    downstream_id: uuid.UUID,
    emitter: EmitterEnvelope = _DEFAULT_EMITTER,
) -> uuid.UUID | None:
    upstream_exists, upstream_project_id, upstream_tenant_id = _scope_from_asset(
        session,
        upstream_kind,
        upstream_id,
        emitter,
    )
    downstream_exists, downstream_project_id, downstream_tenant_id = _scope_from_asset(
        session,
        downstream_kind,
        downstream_id,
        emitter,
    )
    if not upstream_exists or not downstream_exists:
        raise EdgeEndpointNotVisible("record_edge requires existing endpoint assets")
    if upstream_tenant_id != downstream_tenant_id:
        raise ValueError("record_edge endpoints resolve to different tenants")
    if upstream_project_id != downstream_project_id:
        raise ValueError("record_edge endpoints resolve to different projects")

    if tenant_id is not None:
        requested_tenant_id = require_lineage_tenant_id(
            tenant_id,
            operation="record_edge",
        )
        if upstream_tenant_id != requested_tenant_id:
            raise ValueError("record_edge tenant_id does not match endpoint assets")
        return requested_tenant_id

    # Legacy/single-tenant deployments intentionally support projects whose
    # tenant_id is NULL. Lineage remains isolated because both endpoint assets
    # must resolve to the same project above; the NULL tenant then follows the
    # same read scope as the project itself.
    if upstream_tenant_id is None:
        return None

    return require_lineage_tenant_id(upstream_tenant_id, operation="record_edge")


def record_edge(
    session: Session,
    *,
    upstream_kind: AssetKind,
    upstream_id: uuid.UUID,
    downstream_kind: AssetKind,
    downstream_id: uuid.UUID,
    edge_type: str,
    edge_metadata: Optional[dict[str, Any]] = None,
    created_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
    locator: Optional[dict[str, Any]] = None,
    downstream_locator: Optional[dict[str, Any]] = None,
    emitter: Optional[EmitterEnvelope] = None,
    policy_taint: Optional[list[dict[str, Any]]] = None,
    edge_id: uuid.UUID | None = None,
) -> AssetEdge:
    """Idempotent edge insert.

    Re-emitting the same ``(upstream, downstream, edge_type, locator,
    downstream_locator)`` tuple is a no-op — useful for pipeline
    workers that may run the same step more than once. Locator-specific
    edges are intentionally distinct so an extraction can record many
    source-span → output-cell facts between the same two assets without
    collapsing them. ``edge_metadata`` and the emitter envelope on a
    re-emission are ignored; if a producer needs to update them, it
    should record a correction via ``asset_edge_corrections`` or delete
    the existing row first (no helper for either yet — not needed by any
    current caller).

    ``locator`` (added in migration 0181) carries sub-asset citation
    precision — see :class:`~backend.models.assets.edges.AssetEdge` for
    the per-kind shape convention. NULL means "the edge applies to
    the whole asset," which is correct for every transform / publish
    edge today.

    ``downstream_locator`` pins the output-side region when the edge
    is about a specific target property/span/cell. It is stored as a
    promoted column and inside the canonical provenance envelope.

    ``emitter`` (added in migration 0181) is the canonical envelope
    for new callers to attribute the edge. When passed:

    - ``emitter.user_id`` overrides the legacy ``created_by``
      parameter (both naming the same column).
    - ``emitter_kind``, ``model_id``, ``conversation_id`` land in the
      promoted columns of the same name.
    - ``tool_name``, ``turn_index``, ``run_id``, and ``extra`` merge
      into ``edge_metadata`` under reserved keys
      (``emitter_tool_name``, ``emitter_turn_index``,
      ``emitter_run_id``) plus caller-supplied keys from
      ``emitter.extra``.

    When ``emitter`` is None (legacy callers), behavior is exactly
    the pre-0181 shape: ``created_by`` goes to the column of the
    same name, ``emitter_kind`` defaults to ``'system'``, and the
    other emitter columns are NULL. Tests and existing production
    code paths therefore need no update.

    Every new edge stores a server-built
    ``edge_metadata['provenance_envelope']``. Caller metadata is
    preserved next to it, but a caller-provided envelope is replaced
    so producers cannot spoof canonical provenance fields.

    ``policy_taint`` carries audit-safe policy metadata for derived
    outputs whose values depend on restricted ontology inputs. It is
    stored only inside the canonical provenance envelope and must not
    contain raw source values.

    Edge-type validation: every call validates ``edge_type``
    against :mod:`backend.modules.lineage.registry`. Unknown types
    raise :class:`~backend.modules.lineage.registry.UnknownEdgeTypeError`.
    The registry is process-cached and refreshes on miss, so the
    validation cost is one in-memory set lookup on the hot path.
    """
    from backend.modules.lineage.registry import validate_edge_type

    # Legacy callers (no envelope) reuse the shared default so the
    # hot path doesn't pay for a per-call dataclass allocation.
    if emitter is None:
        emitter = _DEFAULT_EMITTER

    # ``emitter.user_id`` wins over the legacy ``created_by`` param
    # when both are set. New callers should prefer the envelope; the
    # bare ``created_by`` keyword stays for backward compatibility.
    user_id = emitter.user_id if emitter.user_id is not None else created_by
    if emitter.emitter_kind in {EMITTER_KIND_AGENT, EMITTER_KIND_USER_DIRECT} and user_id is None:
        raise ValueError(f"{emitter.emitter_kind} lineage edges require an actor user_id")

    tenant_id = _resolve_edge_tenant_id(
        session,
        tenant_id=tenant_id,
        upstream_kind=upstream_kind,
        upstream_id=upstream_id,
        downstream_kind=downstream_kind,
        downstream_id=downstream_id,
        emitter=emitter,
    )
    validate_edge_type(session, edge_type, tenant_id=tenant_id)
    locator = validate_asset_locator(
        upstream_kind,
        locator,
        role=f"{upstream_kind.value} locator",
    )
    downstream_locator = validate_asset_locator(
        downstream_kind,
        downstream_locator,
        role=f"{downstream_kind.value} downstream_locator",
    )

    # Skip the dict-merge entirely when there's nothing on the
    # envelope's metadata side AND no caller-supplied extras — the
    # legacy path with no emitter is the common case and shouldn't
    # pay for a no-op dict copy. When we do merge we build a fresh
    # dict so the caller's ``edge_metadata`` is never mutated
    # (asserted by ``test_caller_edge_metadata_not_mutated``).
    has_emitter_metadata = (
        emitter.tool_name is not None
        or emitter.turn_index is not None
        or emitter.run_id is not None
        or bool(emitter.extra)
    )
    final_metadata: Optional[dict[str, Any]]
    if not has_emitter_metadata:
        final_metadata = edge_metadata
    else:
        merged_metadata: dict[str, Any] = dict(edge_metadata) if edge_metadata else {}
        if emitter.tool_name is not None:
            merged_metadata[EMITTER_METADATA_KEY_TOOL_NAME] = emitter.tool_name
        if emitter.turn_index is not None:
            merged_metadata[EMITTER_METADATA_KEY_TURN_INDEX] = emitter.turn_index
        if emitter.run_id is not None:
            merged_metadata[EMITTER_METADATA_KEY_RUN_ID] = str(emitter.run_id)
        # Caller ``extra`` overrides auto-merged emitter keys so the
        # caller has the last word.
        if emitter.extra:
            merged_metadata.update(emitter.extra)
        final_metadata = merged_metadata if merged_metadata else None

    provenance_envelope = build_provenance_envelope(
        input_assets=[
            provenance_asset_ref(
                upstream_kind,
                upstream_id,
                locator=locator,
                role="input_assets[0]",
            )
        ],
        output_assets=[
            provenance_asset_ref(
                downstream_kind,
                downstream_id,
                locator=downstream_locator,
                role="output_assets[0]",
            )
        ],
        tenant_id=tenant_id,
        emitter=emitter,
        policy_taint=policy_taint or (),
    )
    final_metadata = attach_provenance_envelope(final_metadata, provenance_envelope)

    values = {
        "id": edge_id if edge_id is not None else uuid.uuid4(),
        "tenant_id": tenant_id,
        "project_branch_id": current_project_branch_id(),
        "upstream_kind": upstream_kind.value,
        "upstream_id": upstream_id,
        "downstream_kind": downstream_kind.value,
        "downstream_id": downstream_id,
        "edge_type": edge_type,
        "edge_metadata": final_metadata,
        "locator": locator,
        "downstream_locator": downstream_locator,
        "emitter_kind": emitter.emitter_kind,
        "model_id": emitter.model_id,
        "conversation_id": emitter.conversation_id,
        "created_by": user_id,
    }
    insert_stmt = pg_insert(AssetEdge).values(**values)
    # A no-op ``DO UPDATE`` still creates a fresh PostgreSQL heap tuple,
    # writes WAL, dirties every edge index, and fires update machinery. Use
    # INSERT-or-read instead. The read is deliberately a second statement: if
    # this insert waited for a concurrent winner, a fresh READ COMMITTED
    # snapshot can see that winner whereas the INSERT statement's snapshot
    # cannot. A concurrent delete between the two statements simply retries.
    edge: AssetEdge | None = None
    created = False
    for _attempt in range(3):
        edge = session.scalars(
            insert_stmt.on_conflict_do_nothing(index_elements=_DEDUP_KEYS).returning(AssetEdge)
        ).first()
        if edge is not None:
            created = True
            break
        edge = session.scalars(select(AssetEdge).where(*_dedup_key_predicates(values))).first()
        if edge is not None:
            break
    if edge is None:
        raise RuntimeError("asset edge conflict row disappeared during idempotent insert")
    if not created:
        return edge
    return edge


def update_edge(
    session: Session,
    edge: AssetEdge,
    *,
    upstream_kind: AssetKind | None = None,
    upstream_id: uuid.UUID | None = None,
    edge_type: str | None = None,
    locator: Optional[dict[str, Any]] | None = None,
    downstream_locator: Optional[dict[str, Any]] | None = None,
    edge_metadata: Optional[dict[str, Any]] | None = None,
) -> AssetEdge:
    """Update a lineage edge through the lineage service front door.

    Manual citation edits are still edits to provenance. Keeping them here
    prevents route handlers from directly mutating ``AssetEdge`` rows and
    preserves the same registry and locator validation used by edge creation.
    """
    from backend.modules.lineage.registry import validate_edge_type
    from backend.modules.permissions.data_access.marking_lineage import (
        authorize_marking_lineage_inputs,
    )

    authorize_marking_lineage_inputs(session)

    next_upstream_kind = upstream_kind or AssetKind(edge.upstream_kind)
    next_edge_type = edge_type or edge.edge_type
    validate_edge_type(session, next_edge_type, tenant_id=edge.tenant_id)
    next_locator = validate_asset_locator(
        next_upstream_kind,
        locator,
        role=f"{next_upstream_kind.value} locator",
    )
    next_downstream_kind = AssetKind(edge.downstream_kind)
    next_downstream_locator = validate_asset_locator(
        next_downstream_kind,
        downstream_locator,
        role=f"{next_downstream_kind.value} downstream_locator",
    )

    edge.upstream_kind = next_upstream_kind.value
    if upstream_id is not None:
        edge.upstream_id = upstream_id
    edge.edge_type = next_edge_type
    edge.locator = next_locator
    edge.downstream_locator = next_downstream_locator
    edge.edge_metadata = edge_metadata
    session.add(edge)
    session.flush()
    session.refresh(edge)
    return edge


def delete_edge(session: Session, edge: AssetEdge) -> None:
    """Delete a lineage edge through the lineage service front door."""
    from backend.modules.permissions.data_access.marking_lineage import (
        authorize_marking_lineage_inputs,
    )

    authorize_marking_lineage_inputs(session)
    session.delete(edge)
    session.flush()


def delete_edges(session: Session, edge_ids: list[uuid.UUID]) -> int:
    """Delete many lineage edges in one statement. Returns rows deleted."""
    if not edge_ids:
        return 0
    from backend.modules.permissions.data_access.marking_lineage import (
        authorize_marking_lineage_inputs,
    )

    authorize_marking_lineage_inputs(session)
    result = session.execute(delete(AssetEdge).where(col(AssetEdge.id).in_(edge_ids)))
    return int(cast(CursorResult[Any], result).rowcount or 0)


__all__ = [
    "EdgeEndpointNotVisible",
    "EMITTER_METADATA_KEY_RUN_ID",
    "EMITTER_METADATA_KEY_TOOL_NAME",
    "EMITTER_METADATA_KEY_TURN_INDEX",
    "delete_edge",
    "delete_edges",
    "record_edge",
    "update_edge",
]
