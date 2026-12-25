"""Read current relationship evidence independently of reclaimed scratch ledgers."""

from uuid import UUID

from sqlmodel import select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_relationships import (
    RetainedRelationshipPage,
    _direct_targets,
    _verify_relationship_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_inputs import (
    require_source_recovery_inputs,
)


def read_current_relationship_page(
    session,
    *,
    mapping,
    table,
    pins,
    resolved,
    projection_envelope,
    check_cancel,
    after_key="",
    page_size=128,
):
    """Return scoped provenance observations, never a graph completion certificate.

    The worker must match every returned pair and interval against complete
    immutable-source evidence, prove all remaining targets absent, reconcile
    reverse coverage and fence revisions before publishing any baseline.
    """
    if type(page_size) is not int or not 1 <= page_size <= 2000 or not callable(check_cancel):
        raise ValueError("Current relationship evidence requires a bounded cancellable page")
    if after_key and str(UUID(after_key)) != after_key:
        raise ValueError("Current relationship cursor must be a canonical UUID")
    check_cancel()
    require_source_recovery_inputs(
        session, mapping=mapping, table=table, pins=pins, check_cancel=check_cancel
    )
    dependencies = relationship_dependency_fingerprint(session, mapping=mapping)
    envelope = projection_envelope
    if (
        pins.get("relationship_dependencies") != dependencies
        or any(
            item["latest_run_status"] in {"queued", "running", "stalled"} for item in dependencies
        )
        or (envelope.project_id, envelope.tenant_id, envelope.project_branch_id)
        != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
        or envelope.source.asset_kind.value != "datatable"
        or envelope.source.asset_id != table.id
        or envelope.projector_id != f"tabular_relationship_join:{mapping.id}"
        or envelope.write_scope != envelope.projector_id
    ):
        raise ValueError("Current relationship evidence differs from pinned source or scope")
    for item in resolved:
        session.refresh(item.target_mapping, with_for_update={"read": True})
    by_type = _direct_targets(mapping, resolved)
    edge = EntityRelationship
    query = select(edge.id).where(
        edge.project_id == mapping.project_id,
        edge.tenant_id == mapping.tenant_id,
        edge.projector_id == envelope.projector_id,
        owned_by_clause(edge, mapping.project_branch_id),
    )
    if after_key:
        query = query.where(edge.id > UUID(after_key))
    ids = session.exec(query.order_by(edge.id).limit(page_size)).all()
    if not ids:
        return RetainedRelationshipPage((), after_key, True)
    observations, _ = _verify_relationship_ids(
        session,
        mapping=mapping,
        table=table,
        ids=ids,
        by_type=by_type,
        envelope=envelope,
        check_cancel=check_cancel,
    )
    check_cancel()
    return RetainedRelationshipPage(tuple(observations), str(ids[-1]), len(ids) < page_size)
