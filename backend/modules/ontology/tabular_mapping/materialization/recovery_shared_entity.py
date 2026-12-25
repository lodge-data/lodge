"""Verify shared entities owned by another filtered view of the same source."""

from sqlmodel import select

from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_binding import (
    _canonical,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    tabular_entity_projector_id,
    tabular_entity_write_scope,
)


def shared_entity_owner(session, *, entity, mapping, table, binding, merged):
    """Return owner witnesses for a preserved same-table, same-identity reference.

    Ordinary upserts leave another mapping's entity values and provenance alone.
    Recovery may do the same only with an intact scoped owner contribution, an
    identical identity and a distinct literal row filter. The caller must fence
    these witnesses across commits and still verify the incoming contribution,
    claims and timeline values. No entity values are repaired or recertified here.
    """
    if entity.source_mapping_id in (None, mapping.id):
        return None
    owner = session.exec(
        select(TabularOntologyMapping)
        .where(
            TabularOntologyMapping.id == entity.source_mapping_id,
            TabularOntologyMapping.project_id == mapping.project_id,
            TabularOntologyMapping.tenant_id == mapping.tenant_id,
            owned_by_clause(TabularOntologyMapping, mapping.project_branch_id),
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).one_or_none()
    config = owner.mapping_config if owner is not None else {}
    incoming = mapping.mapping_config or {}
    filters = config.get("row_filter", {})
    if (
        owner is None
        or owner.status != "active"
        or owner.datatable_id != table.id
        or config.get("aggregation") != "time_series"
        or config.get("entity_type") != incoming.get("entity_type")
        or entity.entity_type != incoming.get("entity_type")
        or set(config.get("identity_columns", [])) != set(incoming.get("identity_columns", []))
        or not isinstance(filters, dict)
        or not filters
        or not isinstance(incoming.get("row_filter"), dict)
        or not incoming["row_filter"]
        or _canonical(filters) == _canonical(incoming.get("row_filter", {}))
        or not is_owned_by(entity, mapping.project_branch_id, session=session)
        or (entity.archived_at is not None and entity.id not in merged)
    ):
        raise ValueError("Shared entity owner is outside the verified source contract")
    contributions = session.exec(
        select(EntityTabularContribution)
        .where(
            EntityTabularContribution.mapping_id == owner.id,
            EntityTabularContribution.datatable_id == table.id,
            EntityTabularContribution.project_id == mapping.project_id,
            EntityTabularContribution.tenant_id == mapping.tenant_id,
            EntityTabularContribution.entity_id == entity.id,
            EntityTabularContribution.row_key == binding["row_key"],
            owned_by_clause(EntityTabularContribution, mapping.project_branch_id),
        )
        .limit(2)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    if len(contributions) != 1:
        raise ValueError("Shared entity requires exactly one owning source contribution")
    contribution = contributions[0]
    identity = binding.get("identity_values", binding.get("identity_filter"))
    metadata = (entity.properties or {}).get("_tabular", {})
    if (
        contribution.relationship_id is not None
        or contribution.relationship_key is not None
        or contribution.error is not None
        or contribution.source_transaction_id != table.live_transaction_id
        or _canonical(contribution.identity_values) != _canonical(identity)
        or any(
            k not in contribution.source_columns
            or _canonical(contribution.source_columns[k]) != _canonical(v)
            for k, v in {**identity, **filters}.items()
        )
        or entity.source_identity_key != binding["row_key"]
        or entity.source_asset_kind != "datatable"
        or entity.source_asset_id != table.id
        or entity.projector_id != tabular_entity_projector_id(owner.id)
        or entity.write_scope != tabular_entity_write_scope(owner.id, entity.entity_type)
        or not isinstance(metadata, dict)
        or metadata.get("mapping_id") != str(owner.id)
        or metadata.get("datatable_id") != str(table.id)
        or metadata.get("row_key") != binding["row_key"]
        or _canonical(metadata.get("identity")) != _canonical(identity)
    ):
        raise ValueError("Shared entity provenance differs from its owning source binding")
    return {"mapping_id": owner.id, "contribution_id": contribution.id}
