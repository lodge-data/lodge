"""Bind complete source-derived evidence to current entity contributions."""

import json

from sqlmodel import select

from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause, owner_of
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import EntityTabularContribution as Contribution
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef as Source
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import require_scope
from backend.modules.ontology.timeseries.cache_source import identity_key


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def read_timeline_binding(session, *, mapping, table, source_id, pins, spool, check_cancel):
    """Return a locked current binding, without claiming historical checkpoint retention.

    Caller owns the worker lease and fences returned revisions across commits.
    Entity properties, identifier claims, cache values and total identity coverage
    still require separate checks. No output or completion metadata is written.
    """
    try:
        check_cancel()
        if not spool.sealed:
            raise ValueError("Timeline binding requires complete source evidence")
        session.refresh(mapping, with_for_update=True)
        session.refresh(table, with_for_update=True)
        require_scope(mapping, table)
        config = mapping.mapping_config or {}
        identities = config.get("identity_columns", [])
        filters = config.get("row_filter", {})
        if (
            config.get("aggregation") != "time_series"
            or config.get("relationship_mappings")
            or not identities
            or len(set(identities)) != len(identities)
            or not isinstance(filters, dict)
            or table.live_transaction_id is None
            or pins.get("source_transaction_id") != str(table.live_transaction_id)
            or pins.get("mapping_fingerprint") != mapping_content_fingerprint(mapping)
            or pins.get("schema_fingerprint") != mapping.schema_fingerprint
        ):
            raise ValueError("Timeline binding inputs differ from pinned source proof")
        owner = owner_of(mapping, session=session)
        if not is_owned_by(table, owner, session=session):
            raise ValueError("Timeline table is outside the mapping branch")
        source = session.exec(
            select(Source)
            .where(
                Source.id == source_id,
                Source.mapping_id == mapping.id,
                Source.datatable_id == table.id,
                Source.project_id == mapping.project_id,
                Source.tenant_id == mapping.tenant_id,
                owned_by_clause(Source, owner),
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        ).one_or_none()
        if (
            source is None
            or set(source.identity_filter) != set(identities) | set(filters)
            or source.identity_filter_key != _identity_filter_key(source.identity_filter)
            or source.definition_fingerprint
            != definition_fingerprint(config.get("time_series_properties", []))
            or any(
                _canonical(source.identity_filter[k]) != _canonical(v) for k, v in filters.items()
            )
        ):
            raise ValueError("Timeline source binding changed scope, definition or filter")
        key = json.dumps(
            identity_key(source.identity_filter, sorted(identities)),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        representative, shadows = spool.entity_evidence(key)
        values = {name: representative.get(name) for name in identities}
        expected_filter = {**values, **filters}
        if (
            _canonical(expected_filter) != _canonical(source.identity_filter)
            or any(_canonical(representative.get(k)) != _canonical(v) for k, v in filters.items())
            or PREPARED_TIME_SERIES_SHADOWS in representative
        ):
            raise ValueError("Timeline representative differs from current source identity")
        row_key = _row_key(table.id, values)
        contributions = session.exec(
            select(Contribution)
            .where(
                Contribution.tenant_id == mapping.tenant_id,
                Contribution.mapping_id == mapping.id,
                Contribution.row_key == row_key,
                owned_by_clause(Contribution, owner),
            )
            .limit(2)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        ).all()
        if len(contributions) != 1:
            raise ValueError("Timeline identity requires one current contribution")
        contribution = contributions[0]
        if (
            contribution.project_id != mapping.project_id
            or contribution.datatable_id != table.id
            or contribution.entity_id != source.entity_id
            or contribution.source_transaction_id != table.live_transaction_id
            or contribution.relationship_id is not None
            or contribution.relationship_key is not None
            or contribution.error is not None
            or _canonical(contribution.identity_values) != _canonical(values)
            or _canonical(contribution.source_columns) != _canonical(representative)
        ):
            raise ValueError("Timeline contribution differs from complete source evidence")
        entity = session.exec(
            select(Entity)
            .where(
                Entity.id == source.entity_id,
                Entity.project_id == mapping.project_id,
                Entity.tenant_id == mapping.tenant_id,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        ).one_or_none()
        if entity is None or not is_owned_by(entity, owner, session=session):
            raise ValueError("Timeline entity is outside the source scope")
        check_cancel()
        return dict(
            source_id=source.id,
            source_revision=source.updated_at,
            entity_id=entity.id,
            entity_revision=entity.updated_at,
            contribution_id=contribution.id,
            contribution_revision=contribution.updated_at,
            row_key=row_key,
            identity_filter=expected_filter,
            identity_values=values,
            payload={**representative, PREPARED_TIME_SERIES_SHADOWS: shadows},
        )
    except BaseException:
        spool.failed = True
        raise


def verify_timeline_entity(
    session,
    *,
    mapping,
    table,
    source_id,
    pins,
    spool,
    validation,
    projection_envelope,
    check_cancel,
):
    """Bind source evidence and compare current entity values and claims without writes."""
    from backend.modules.ontology.tabular_mapping.materialization.recovery_entities import (
        verify_bound_entity_rows,
    )

    try:
        binding = read_timeline_binding(
            session,
            mapping=mapping,
            table=table,
            source_id=source_id,
            pins=pins,
            spool=spool,
            check_cancel=check_cancel,
        )
        config = mapping.mapping_config or {}
        if _canonical(validation.row_filter) != _canonical(config.get("row_filter", {})) or sorted(
            validation.identity_columns
        ) != sorted(config.get("identity_columns", [])):
            raise ValueError("Entity validation differs from the source proof mapping")
        shared_owners = {}
        projections = verify_bound_entity_rows(
            session,
            shared_owner_pins=shared_owners,
            rows=(binding,),
            identity_field="identity_values",
            mapping=mapping,
            table=table,
            validation=validation,
            projection_envelope=projection_envelope,
            check_cancel=check_cancel,
        )
        if binding["entity_id"] in shared_owners:
            binding["shared_owner"] = shared_owners[binding["entity_id"]]
        contribution = session.get(Contribution, binding["contribution_id"])
        expected_projection = projections[binding["entity_id"]]
        # Historical producer stamps stay untouched. Every source/output locator
        # and stable projection field must still match the current contract.
        stable_projection = {
            key: value
            for key, value in expected_projection.items()
            if key not in {"projection_run_id", "source_materialization_id"}
        }
        actual_projection = {key: getattr(contribution, key) for key in stable_projection}
        if json.dumps(
            actual_projection, sort_keys=True, default=str, allow_nan=False
        ) != json.dumps(stable_projection, sort_keys=True, default=str, allow_nan=False):
            raise ValueError("Timeline contribution projection differs from source output")
        from backend.modules.ontology.tabular_mapping.materialization.recovery_claims import (
            verify_current_claim_bindings,
        )

        binding["claim_revisions"] = verify_current_claim_bindings(
            session,
            rows=(binding,),
            mapping=mapping,
            table=table,
            projection_envelope=projection_envelope,
            check_cancel=check_cancel,
        )
        return binding
    except BaseException:
        spool.failed = True
        raise
