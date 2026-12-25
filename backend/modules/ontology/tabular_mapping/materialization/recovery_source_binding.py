"""Batch-bind immutable source evidence to current outputs without checkpoint reuse."""

from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import EntityTabularContribution as Contribution
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef as Source
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_inputs import (
    require_source_recovery_inputs,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_binding import (
    _canonical,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)


def bind_source_evidence_page(session, *, mapping, table, pins, page, check_cancel):
    """Lock exact current bindings for a bounded page of source-derived inputs.

    The worker must supply fully consumed immutable-source evidence and separately
    verify entity values, claims, graph/cache coverage and revisions at completion.
    This function cannot establish a baseline or restore a reclaimed checkpoint.
    """
    check_cancel()
    if not 0 < len(page) <= 128:
        raise ValueError("Source binding requires a bounded nonempty page")
    owner = require_source_recovery_inputs(
        session, mapping=mapping, table=table, pins=pins, check_cancel=check_cancel
    )
    config = mapping.mapping_config or {}
    identities = config.get("identity_columns", [])
    if not identities or len(set(identities)) != len(identities):
        raise ValueError("Source binding requires distinct identity columns")
    keyed = {}
    for evidence in page:
        values = evidence["identity_values"]
        representative = evidence["representative"]
        if (
            set(values) != set(identities)
            or _canonical(values)
            != _canonical({name: representative.get(name) for name in identities})
            or PREPARED_TIME_SERIES_SHADOWS in representative
            or not isinstance(evidence["shadows"], dict)
        ):
            raise ValueError("Source representative differs from its identity")
        key = _row_key(table.id, values)
        if key in keyed:
            raise ValueError("Source binding page repeats an identity")
        keyed[key] = evidence
    contributions = session.exec(
        select(Contribution)
        .where(
            Contribution.tenant_id == mapping.tenant_id,
            Contribution.project_id == mapping.project_id,
            Contribution.mapping_id == mapping.id,
            Contribution.datatable_id == table.id,
            col(Contribution.row_key).in_(list(keyed)),
            owned_by_clause(Contribution, owner),
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    by_key = {item.row_key: item for item in contributions}
    if len(contributions) != len(keyed) or set(by_key) != set(keyed):
        raise ValueError("Source identities require exactly one current contribution each")
    expected_filters = {_identity_filter_key(item["identity_values"]) for item in page}
    sources = session.exec(
        select(Source)
        .where(
            Source.tenant_id == mapping.tenant_id,
            Source.project_id == mapping.project_id,
            Source.mapping_id == mapping.id,
            Source.datatable_id == table.id,
            col(Source.identity_filter_key).in_(list(expected_filters)),
            owned_by_clause(Source, owner),
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    by_filter = {item.identity_filter_key: item for item in sources}
    if len(sources) != len(keyed) or set(by_filter) != expected_filters:
        raise ValueError("Source identities require exactly one current timeline binding each")
    entity_ids = {item.entity_id for item in contributions}
    if None in entity_ids or len(entity_ids) != len(keyed):
        raise ValueError("Source identities repeat or omit an entity binding")
    revisions = dict(
        session.exec(
            select(Entity.id, Entity.updated_at)
            .where(
                col(Entity.id).in_(entity_ids),
                Entity.tenant_id == mapping.tenant_id,
                Entity.project_id == mapping.project_id,
                owned_by_clause(Entity, owner),
            )
            .with_for_update(read=True)
        ).all()
    )
    if set(revisions) != entity_ids:
        raise ValueError("Source entity binding is missing or outside recovery scope")
    definition = definition_fingerprint(config.get("time_series_properties", []))
    result = []
    for key, evidence in keyed.items():
        contribution = by_key[key]
        values = evidence["identity_values"]
        source = by_filter[_identity_filter_key(values)]
        if (
            source.entity_id != contribution.entity_id
            or source.definition_fingerprint != definition
            or _canonical(source.identity_filter) != _canonical(values)
            or contribution.source_transaction_id != table.live_transaction_id
            or contribution.relationship_id is not None
            or contribution.relationship_key is not None
            or contribution.error is not None
            or _canonical(contribution.identity_values) != _canonical(values)
            or _canonical(contribution.source_columns) != _canonical(evidence["representative"])
        ):
            raise ValueError("Current output binding differs from complete source evidence")
        result.append(
            dict(
                source_id=source.id,
                source_revision=source.updated_at,
                entity_id=contribution.entity_id,
                entity_revision=revisions[contribution.entity_id],
                contribution_id=contribution.id,
                contribution_revision=contribution.updated_at,
                row_key=key,
                identity_values=values,
                identity_filter=values,
                payload={
                    **evidence["representative"],
                    PREPARED_TIME_SERIES_SHADOWS: evidence["shadows"],
                },
            )
        )
    check_cancel()
    return result
