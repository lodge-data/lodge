"""Asset materialization lineage helpers."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.service.tenant_scope import require_lineage_tenant_id
from backend.modules.lineage.service.traversal import upstream_of
from backend.modules.provenance import (
    MAX_PROVENANCE_ASSET_REFS,
    attach_provenance_envelope,
    build_provenance_envelope,
    provenance_asset_ref,
)

#: Hard cap on the serialized ``metadata_json`` payload. The stream
#: accepts producer-supplied data (pipeline workers, connectors), and
#: an unbounded JSONB column is a storage-abuse vector. 64 KB is
#: generous for real metadata and small enough that a misbehaving
#: producer can't flood the table.
MAX_MATERIALIZATION_METADATA_BYTES = 64 * 1024


class MaterializationMetadataTooLargeError(ValueError):
    """Raised when ``metadata`` exceeds the per-event size cap."""


class MaterializationBlockedByQualityError(ValueError):
    """Raised when a required upstream quality rule is not passing."""


def _tenant_id_from_materialized_asset(
    session: Session,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
) -> tuple[bool, uuid.UUID | None, uuid.UUID | None]:
    model = model_for(asset_kind)
    asset = visible_scoped_row_or_none(session, model, asset_id)
    if asset is None and asset_kind == AssetKind.ONTOLOGY_OPERATION:
        asset = visible_scoped_row_or_none(
            session,
            OntologyOperationTypeDefinition,
            asset_id,
        )
    if asset is None:
        return False, None, None
    asset_project_id = getattr(asset, "project_id", None)
    if asset_project_id is None:
        return False, None, None
    project = session.get(Project, asset_project_id)
    if project is None:
        return False, None, asset_project_id
    return True, project.tenant_id, asset_project_id


def record_materialization(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    run_id: Optional[uuid.UUID] = None,
    metadata: Optional[dict[str, Any]] = None,
    tenant_id: Optional[uuid.UUID] = None,
    project_id: Optional[uuid.UUID] = None,
    emitter: Optional[EmitterEnvelope] = None,
    status: str = "succeeded",
    failure_summary: Optional[str] = None,
) -> AssetMaterialization:
    """Record one materialization event.

    Append-only — no idempotency. Every call produces a distinct row
    so the stream captures retries, re-ingestions, and manual edits
    as separate events. Callers that want deduplication compute it
    on the read side (typically "max emitted_at per asset").

    ``metadata`` is capped at
    :data:`MAX_MATERIALIZATION_METADATA_BYTES` when serialized; larger
    payloads raise :class:`MaterializationMetadataTooLargeError`.
    The helper also attaches a canonical provenance envelope under
    ``metadata_json['provenance_envelope']``. The envelope references
    current upstream lineage edges as inputs and this materialized
    asset as the output.
    """
    asset_exists, asset_tenant_id, resolved_project_id = _tenant_id_from_materialized_asset(
        session,
        asset_kind,
        asset_id,
    )
    if not asset_exists:
        raise ValueError("record_materialization requires an existing asset")
    if tenant_id is not None:
        tenant_id = require_lineage_tenant_id(
            tenant_id,
            operation="record_materialization",
        )
    elif asset_tenant_id is not None:
        raise ValueError("record_materialization tenant_id does not match asset")
    if asset_tenant_id != tenant_id:
        raise ValueError("record_materialization tenant_id does not match asset")
    if project_id is not None and resolved_project_id != project_id:
        raise ValueError("record_materialization project_id does not match asset")
    project_id = resolved_project_id
    upstream_edges = upstream_of(
        session,
        asset_kind=asset_kind,
        asset_id=asset_id,
        tenant_id=tenant_id,
    )
    upstream_refs = [(edge.upstream_kind, edge.upstream_id) for edge in upstream_edges]
    if upstream_refs:
        from backend.modules.quality import failing_required_quality_rules

        blockers = failing_required_quality_rules(
            session,
            upstream_refs,
            tenant_id=tenant_id,
        )
        if blockers:
            names = ", ".join(sorted(rule.name for rule in blockers[:5]))
            suffix = "" if len(blockers) <= 5 else f" and {len(blockers) - 5} more"
            raise MaterializationBlockedByQualityError(
                f"required upstream quality rules are not passing: {names}{suffix}"
            )
    if metadata is not None:
        import json

        size = len(json.dumps(metadata).encode("utf-8"))
        if size > MAX_MATERIALIZATION_METADATA_BYTES:
            raise MaterializationMetadataTooLargeError(
                f"materialization metadata is {size} bytes; "
                f"maximum is {MAX_MATERIALIZATION_METADATA_BYTES}"
            )
    max_input_refs = max(MAX_PROVENANCE_ASSET_REFS - 1, 0)
    envelope_input_edges = upstream_edges[:max_input_refs]
    omitted_input_count = max(len(upstream_edges) - len(envelope_input_edges), 0)
    provenance_envelope = build_provenance_envelope(
        input_assets=[
            provenance_asset_ref(
                AssetKind(edge.upstream_kind),
                edge.upstream_id,
                locator=edge.locator,
                role=f"input_assets[{index}]",
            )
            for index, edge in enumerate(envelope_input_edges)
        ],
        output_assets=[
            provenance_asset_ref(
                asset_kind,
                asset_id,
                role="output_assets[0]",
            )
        ],
        tenant_id=tenant_id,
        project_id=project_id,
        emitter=emitter,
        run_id=run_id,
        status=status,
        failure_summary=failure_summary,
        input_assets_omitted_count=omitted_input_count,
    )
    metadata = attach_provenance_envelope(metadata, provenance_envelope)
    event = AssetMaterialization(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        asset_kind=asset_kind.value,
        asset_id=asset_id,
        run_id=run_id,
        emitted_at=utcnow(),
        metadata_json=metadata,
    )
    session.add(event)
    session.flush()
    return event


def latest_materialization(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[AssetMaterialization]:
    """Most recent materialization event for this asset, or None.

    Powered by ``ix_asset_materializations_asset_emitted`` — one
    index lookup regardless of stream depth. Pre-backfill callers
    pass ``tenant_id=None`` which matches NULL rows only; post-
    multitenancy callers MUST pass their tenant id.
    """
    stmt = (
        select(AssetMaterialization)
        .where(col(AssetMaterialization.asset_kind) == asset_kind.value)
        .where(col(AssetMaterialization.asset_id) == asset_id)
        # ``id DESC`` tiebreaks when two concurrent writers land in the
        # same ``emitted_at`` tick (UUIDv4 isn't time-sorted but does
        # break ties deterministically instead of returning whichever
        # row the planner happened to hand back).
        .order_by(
            col(AssetMaterialization.emitted_at).desc(),
            col(AssetMaterialization.id).desc(),
        )
        .limit(1)
    )
    stmt = stmt.where(branch_scope_clause(AssetMaterialization))
    if tenant_id is None:
        stmt = stmt.where(col(AssetMaterialization.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetMaterialization.tenant_id) == tenant_id)
    return session.scalars(stmt).one_or_none()


__all__ = [
    "MAX_MATERIALIZATION_METADATA_BYTES",
    "MaterializationBlockedByQualityError",
    "MaterializationMetadataTooLargeError",
    "latest_materialization",
    "record_materialization",
]
