import json
import logging
import uuid
from typing import Optional

from sqlalchemy import func
from sqlmodel import Session, col, or_, select

from backend.core.auth.base import AuthUser
from backend.core.publishing.base import get_adapter
from backend.core.registry import (
    SnapshotRecorder,
    get_workspace_module_by_type,
)
from backend.models.assets.versions import AssetVersion
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.workspaces.network import NetworkWorkspace
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.versions import AssetVersionError

logger = logging.getLogger(__name__)


class PayloadTooLargeError(ValueError):
    """Snapshot payload exceeds the per-publication size cap."""


MAX_PAYLOAD_BYTES = 50 * 1024 * 1024


def source_kind_for(source_type: str) -> Optional[AssetKind]:
    """Look up the canonical ``AssetKind`` for a source type with a
    single static backing kind.

    Returns ``None`` for polymorphic types like ``"network"`` whose
    upstream kind depends on the specific row — use
    :func:`resolve_source_kind` for those.
    """
    if source_type == "network":
        return None
    module = get_workspace_module_by_type(source_type)
    return module.kind if module is not None else None


def resolve_source_kind(
    session: Session,
    source_type: str,
    source_id: uuid.UUID,
) -> Optional[AssetKind]:
    """Resolve the lineage upstream ``AssetKind`` for a specific publication.

    ``"network"`` publications can point at either a
    :class:`NetworkMapping` (legacy) or a :class:`NetworkWorkspace`
    (current), so the per-row lookup decides which kind to emit.
    Other source types resolve via the workspace module registry.

    Authorization precondition: callers MUST verify that
    ``source_id`` belongs to a project the caller has access to
    before invoking this function. The per-row existence check is
    NOT authorization — in isolation it would leak whether a given
    UUID names a workspace vs. a mapping across tenants. The two
    current callers (``publish()`` and ``_backfill_one``) enforce
    project ownership upstream.
    """
    if source_type == "network":
        if session.get(NetworkWorkspace, source_id) is not None:
            return AssetKind.NETWORK_WORKSPACE
        return AssetKind.NETWORK_MAPPING
    return source_kind_for(source_type)


def _snapshot_recorder_for(source_type: str) -> Optional[SnapshotRecorder]:
    """Per-source-type snapshot recorder lookup, sourced from the
    workspace module registry.

    Only source types whose workspace module declares a
    ``snapshot_recorder`` participate in the per-publish checkpoint
    pin. Network publishes its live state directly via the adapter, so
    its module has no recorder; publication has no recorder by
    construction. Recorders flush but do not commit (publish() owns
    the tx); their narrow ``(session, source_id, actor_id)`` signature
    is set up at module registration.
    """
    module = get_workspace_module_by_type(source_type)
    return module.snapshot_recorder if module is not None else None


def publish(
    session: Session,
    *,
    project_id: uuid.UUID,
    source_type: str,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
    visibility: str,
    label: str,
    description: Optional[str] = None,
    parent_publication_id: Optional[uuid.UUID] = None,
    source_version_id: Optional[uuid.UUID] = None,
    actor: Optional[AuthUser] = None,
) -> PublishedDataset:
    """Freeze the source workspace into a new PublishedDataset row.

    Caller is responsible for enforcing project access and (for
    ``visibility == "org"``) admin privileges. This function only
    builds the payload and writes the row.

    ``parent_publication_id`` links the new row into the lineage DAG:
    set when the caller knows the publish originates from a chat that
    was seeded from an existing artifact.

    ``source_version_id`` lets the caller pin to a pre-existing
    :class:`AssetVersion`. Used for non-branchy source types
    (for example, document workspaces) where the version
    history is a flat list of ``asset_versions`` rows rather than a
    branch/commit graph. When provided, the recorder is skipped and
    the publication's ``pinned_asset_version_id`` points at the
    referenced row directly.

    ``actor`` is the person publishing; adapters that export governed table
    rows into the snapshot admit them as this person (see
    :meth:`PublishAdapter.build_snapshot`).
    """
    project = session.get(Project, project_id)
    if project is None:
        raise LookupError(f"Project {project_id} not found")

    adapter = get_adapter(source_type)
    payload, source_name = adapter.build_snapshot(
        session,
        source_id,
        project_id=project_id,
        source_version_id=source_version_id,
        actor=actor,
    )

    payload_bytes = len(json.dumps(payload).encode("utf-8"))
    if payload_bytes > MAX_PAYLOAD_BYTES:
        raise PayloadTooLargeError(
            f"Publication payload is {payload_bytes} bytes; maximum is {MAX_PAYLOAD_BYTES}."
        )

    # Immutable checkpoint: before writing the publication, pin it
    # to a newly-recorded ``asset_versions`` row when a recorder is
    # available for the source type. SAVEPOINT-isolated so a
    # recorder failure can't poison the outer publish transaction —
    # the publication still ships, just without a pin (payload is
    # self-contained so citations remain valid).
    pinned_version_id: Optional[uuid.UUID] = None
    pinned_kind_value: Optional[str] = None
    if source_version_id is not None:
        # Caller pinned to a specific pre-existing AssetVersion. The
        # adapter's build_snapshot already validated kind+ownership,
        # so a None here means the row vanished between validation
        # and pin — an anomaly the publication path must NOT silently
        # paper over. Raising preserves the freeze invariant the
        # caller asked for.
        version_row = session.get(AssetVersion, source_version_id)
        if version_row is None:
            raise LookupError(
                f"Asset version {source_version_id} disappeared between "
                "build_snapshot validation and publication pin"
            )
        if version_row.tenant_id is None:
            version_row.tenant_id = project.tenant_id
            session.add(version_row)
            session.flush()
        elif version_row.tenant_id != project.tenant_id:
            raise LookupError("Asset version tenant does not match publication project")
        pinned_version_id = version_row.id
        pinned_kind_value = version_row.asset_kind
    else:
        recorder = _snapshot_recorder_for(source_type)
        if recorder is not None:
            try:
                with session.begin_nested():
                    version_row = recorder(session, source_id, user_id)
                    pinned_version_id = version_row.id
                    pinned_kind_value = version_row.asset_kind
            except AssetVersionError as e:
                logger.warning(
                    "Publication pin skipped for %s %s: %s",
                    source_type,
                    source_id,
                    e,
                )

    row = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project_id,
        source_type=source_type,
        source_id=source_id,
        source_name_at_publish=source_name,
        published_by=user_id,
        visibility=visibility,
        label=label,
        description=description,
        schema_version=adapter.schema_version,
        payload=payload,
        parent_publication_id=parent_publication_id,
        pinned_asset_version_id=pinned_version_id,
        pinned_asset_kind=pinned_kind_value,
    )
    session.add(row)
    session.flush()

    # Lineage edges — idempotent via the dedup key so re-runs of the
    # publish flow or the backfill never duplicate. Unknown source
    # types skip the "publishes" edge (nice-to-have, not a correctness
    # invariant at the publish layer) but must NOT skip the
    # "derived_from" edge, whose endpoints are both published_datasets
    # and have nothing to do with source_type.
    source_kind = resolve_source_kind(session, source_type, source_id)
    if source_kind is not None:
        record_edge(
            session,
            upstream_kind=source_kind,
            upstream_id=source_id,
            downstream_kind=AssetKind.PUBLISHED_DATASET,
            downstream_id=row.id,
            edge_type="publishes",
            created_by=user_id,
            tenant_id=project.tenant_id,
            edge_metadata={"publication_label": label},
        )
    if parent_publication_id is not None:
        record_edge(
            session,
            upstream_kind=AssetKind.PUBLISHED_DATASET,
            upstream_id=parent_publication_id,
            downstream_kind=AssetKind.PUBLISHED_DATASET,
            downstream_id=row.id,
            edge_type="derived_from",
            created_by=user_id,
            tenant_id=project.tenant_id,
        )
    return row


def count_descendants_by_parent(
    session: Session,
    parent_ids: list[uuid.UUID],
) -> dict[uuid.UUID, int]:
    """Count direct children per parent id. Used by the list endpoint
    so gallery cards can show a descendant badge without N+1 queries.
    """
    if not parent_ids:
        return {}
    stmt = (
        select(
            PublishedDataset.parent_publication_id,
            func.count(col(PublishedDataset.id)),
        )
        .where(col(PublishedDataset.parent_publication_id).in_(parent_ids))
        .group_by(PublishedDataset.parent_publication_id)
    )
    out: dict[uuid.UUID, int] = {}
    for parent_id, n in session.exec(stmt).all():
        if parent_id is not None:
            out[parent_id] = n
    return out


def load_lineage(
    session: Session,
    publication_id: uuid.UUID,
) -> tuple[
    PublishedDataset,
    list[PublishedDataset],
    list[PublishedDataset],
    list[PublishedDataset],
]:
    """Return ``(current, ancestors, children, siblings)``.

    Ancestors walk upward via ``parent_publication_id``, nearest
    first. Children are direct descendants by created_at ascending.
    Siblings share the same parent, excluding the current row.
    """
    current = session.get(PublishedDataset, publication_id)
    if current is None:
        raise LookupError(f"Publication {publication_id} not found")

    ancestors: list[PublishedDataset] = []
    cursor = current.parent_publication_id
    # Bounded walk so a pathological cycle stops at 64 hops rather
    # than looping forever.
    for _ in range(64):
        if cursor is None:
            break
        parent = session.get(PublishedDataset, cursor)
        if parent is None:
            break
        ancestors.append(parent)
        cursor = parent.parent_publication_id

    children_stmt = (
        select(PublishedDataset)
        .where(PublishedDataset.parent_publication_id == publication_id)
        .order_by(col(PublishedDataset.created_at).asc())
    )
    children = list(session.exec(children_stmt).all())

    siblings: list[PublishedDataset] = []
    if current.parent_publication_id is not None:
        sib_stmt = (
            select(PublishedDataset)
            .where(PublishedDataset.parent_publication_id == current.parent_publication_id)
            .where(PublishedDataset.id != publication_id)
            .order_by(col(PublishedDataset.created_at).asc())
        )
        siblings = list(session.exec(sib_stmt).all())

    return current, ancestors, children, siblings


def unpublish(session: Session, publication_id: uuid.UUID) -> None:
    row = session.get(PublishedDataset, publication_id)
    if row is not None:
        session.delete(row)
        session.flush()


def list_visible_publications(
    session: Session,
    *,
    project_id: uuid.UUID,
    source_type: Optional[str],
    user_id: uuid.UUID,
) -> list[PublishedDataset]:
    """Return publications a given user can see in a project.

    Visibility rule: ``org`` publications are visible to anyone with
    project access; ``personal`` publications are visible only to the
    publisher. Project access itself is enforced by the caller.
    """
    stmt = select(PublishedDataset).where(PublishedDataset.project_id == project_id)
    if source_type is not None:
        stmt = stmt.where(PublishedDataset.source_type == source_type)
    stmt = stmt.where(
        or_(
            PublishedDataset.visibility == "org",
            (PublishedDataset.visibility == "personal")
            & (PublishedDataset.published_by == user_id),
        )
    ).order_by(col(PublishedDataset.created_at).desc())
    return list(session.exec(stmt).all())
