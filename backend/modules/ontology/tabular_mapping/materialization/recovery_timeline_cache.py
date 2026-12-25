"""Scoped, locked comparison of normalized timeline cache revisions."""

import json

from sqlalchemy import Text, cast, func
from sqlmodel import col, select

from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause, owner_of
from backend.models.knowledge.entities import Entity
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache as Cache
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache as Matrix
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef as Ref
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition as Definition,
)
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef as Source
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
    legacy_observations,
    matrix_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
    property_signature,
)
from backend.modules.ontology.timeseries.cache_source import identity_key


def _payload_size(model):
    return sum(
        func.coalesce(func.octet_length(cast(getattr(model, name), Text)), 0)
        for name in (
            "observed_at",
            "value_number",
            "value_string",
            "value_boolean",
            "value_datetime",
        )
    )


def _verify_normalized_timeline_source(
    session,
    *,
    mapping,
    table,
    source_id,
    expected_transaction,
    expected_fingerprint,
    spool,
    check_cancel,
    cache_generation_guard=None,
):
    """Compare one source while retaining locks until the caller persists its evidence.

    Returns exact revisions, never publishes completion or changes cached values.
    Sources with neither normalized representation require complete legacy proof.
    Caller owns the recovery lease, tenant authorization and transaction boundary.
    """
    check_cancel()
    session.refresh(mapping, with_for_update=True)
    session.refresh(table, with_for_update=True)
    owner = owner_of(mapping, session=session)
    properties = mapping.mapping_config.get("time_series_properties", [])
    if (
        mapping.datatable_id != table.id
        or mapping.project_id != table.project_id
        or mapping.tenant_id != table.tenant_id
        or not is_owned_by(table, owner, session=session)
        or table.archived_at is not None
        or expected_transaction is None
        or table.live_transaction_id != expected_transaction
        or definition_fingerprint(properties) != expected_fingerprint
    ):
        raise ValueError("Timeline recovery input scope or definition revision changed")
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
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if source is None:
        raise ValueError("Timeline source is outside the recovery scope")
    if cache_generation_guard is not None:
        cache_generation_guard.require_held(session, mapping, source.entity_id)
    identities = sorted(mapping.mapping_config.get("identity_columns", []))
    row_filter = mapping.mapping_config.get("row_filter", {})
    if (
        not identities
        or not isinstance(row_filter, dict)
        or set(source.identity_filter) != set(identities) | set(row_filter)
        or any(
            json.dumps(source.identity_filter.get(key), sort_keys=True, allow_nan=False)
            != json.dumps(value, sort_keys=True, allow_nan=False)
            for key, value in row_filter.items()
        )
        or source.identity_filter_key != _identity_filter_key(source.identity_filter)
        or source.definition_fingerprint != expected_fingerprint
    ):
        raise ValueError("Timeline source identity or definition changed")
    entity = session.exec(
        select(Entity)
        .where(
            Entity.id == source.entity_id,
            Entity.project_id == mapping.project_id,
            Entity.tenant_id == mapping.tenant_id,
            owned_by_clause(Entity, owner),
        )
        .with_for_update(read=True)
    ).one_or_none()
    if entity is None:
        raise ValueError("Timeline source entity is outside the recovery scope")
    definitions = session.exec(
        select(Definition)
        .where(
            Definition.mapping_id == mapping.id,
            Definition.project_id == mapping.project_id,
            Definition.tenant_id == mapping.tenant_id,
            owned_by_clause(Definition, owner),
            Definition.definition_fingerprint == expected_fingerprint,
        )
        .limit(1025)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    if not 0 < len(definitions) <= 1024 or tuple(
        sorted(
            (d.property_name, d.timestamp_column, d.value_column, d.value_type, d.shadow)
            for d in definitions
        )
    ) != property_signature(properties):
        raise ValueError("Timeline current property definitions are incomplete")
    identity = json.dumps(
        identity_key(source.identity_filter, identities), ensure_ascii=False, separators=(",", ":")
    )
    revisions = []
    for model, compare in ((Matrix, matrix_observations), (Cache, legacy_observations)):
        check_cancel()
        key = model.timestamp_column if model is Matrix else model.id
        metadata_query = (
            select(
                key,
                func.cardinality(model.observed_at),
                _payload_size(model),
                model.entity_id,
                model.mapping_id,
                model.tenant_id,
                model.source_transaction_id,
                model.definition_fingerprint,
            )
            .where(model.source_ref_id == source.id)
            .limit(1025)
        )
        if model is Matrix or cache_generation_guard is None:
            metadata_query = metadata_query.with_for_update(read=True)
        metadata = session.exec(metadata_query).all()
        if not metadata:
            continue
        if (
            len(metadata) > 1024
            or sum(row[2] for row in metadata) > 32 * 1024**2
            or any(not row[1] or row[1] * len(definitions) > 1_000_000 for row in metadata)
            or (model is Matrix and len(metadata) != 1)
            or (model is Cache and len(metadata) != len(definitions))
        ):
            raise ValueError("Timeline cached payload exceeds its complete comparison bound")
        if any(
            tuple(row[3:])
            != (
                source.entity_id,
                mapping.id,
                mapping.tenant_id,
                expected_transaction,
                expected_fingerprint,
            )
            for row in metadata
        ):
            raise ValueError("Timeline cache is outside its pinned source revision")
        rows = session.exec(
            select(model)
            .where(model.source_ref_id == source.id)
            .limit(1025)
            .execution_options(populate_existing=True)
        ).all()
        if len(rows) != len(metadata):
            raise ValueError("Timeline cache revisions changed during comparison")
        spool.compare(
            identity,
            compare(rows[0] if model is Matrix else rows, definitions, check_cancel=check_cancel),
        )
        revisions.extend(
            dict(
                kind="matrix" if model is Matrix else "property",
                key=str(row.timestamp_column if model is Matrix else row.id),
                updated_at=row.updated_at.isoformat(),
            )
            for row in rows
        )
    revisions.extend(
        _verify_legacy_source(
            session,
            mapping=mapping,
            table=table,
            source=source,
            owner=owner,
            definitions=definitions,
            expected_transaction=expected_transaction,
            identity=identity,
            spool=spool,
            check_cancel=check_cancel,
            required=not revisions,
            cache_generation_guard=cache_generation_guard,
        )
    )
    check_cancel()
    return dict(
        source_id=str(source.id),
        source_updated_at=source.updated_at.isoformat(),
        identity_filter_key=source.identity_filter_key,
        revisions=revisions,
    )


def verify_normalized_timeline_source(session, *, spool, **kwargs):
    """Discard evidence after any failed binding, payload or value check."""
    try:
        return _verify_normalized_timeline_source(session, spool=spool, **kwargs)
    except BaseException:
        spool.failed = True
        raise


def _verify_legacy_source(
    session,
    *,
    mapping,
    table,
    source,
    owner,
    definitions,
    expected_transaction,
    identity,
    spool,
    check_cancel,
    required,
    cache_generation_guard=None,
):
    check_cancel()
    refs = session.exec(
        select(Ref)
        .where(
            Ref.entity_id == source.entity_id,
            Ref.mapping_id == mapping.id,
            Ref.identity_filter_key == source.identity_filter_key,
            Ref.datatable_id == table.id,
            Ref.project_id == mapping.project_id,
            Ref.tenant_id == mapping.tenant_id,
            owned_by_clause(Ref, owner),
        )
        .limit(1025)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    if not refs and not required:
        return []
    expected = sorted(
        (d.property_name, d.timestamp_column, d.value_column, d.value_type) for d in definitions
    )
    if (
        len(refs) != len(definitions)
        or sorted((r.property_name, r.timestamp_column, r.value_column, r.value_type) for r in refs)
        != expected
        or any(r.identity_filter != source.identity_filter for r in refs)
    ):
        raise ValueError("Legacy timeline references do not completely bind the current source")
    by_id = {ref.id: ref for ref in refs}
    metadata_query = (
        select(
            Cache.id,
            Cache.ref_id,
            func.cardinality(Cache.observed_at),
            _payload_size(Cache),
            Cache.entity_id,
            Cache.mapping_id,
            Cache.tenant_id,
            Cache.source_transaction_id,
            Cache.property_name,
            Cache.value_type,
        )
        .where(col(Cache.ref_id).in_(by_id))
        .limit(1025)
    )
    if cache_generation_guard is None:
        metadata_query = metadata_query.with_for_update(read=True)
    else:
        cache_generation_guard.require_held(session, mapping, source.entity_id)
    metadata = session.exec(metadata_query).all()
    if (
        len(metadata) != len(refs)
        or {row[1] for row in metadata} != set(by_id)
        or sum(row[3] for row in metadata) > 32 * 1024**2
        or any(not row[2] or row[2] * len(definitions) > 1_000_000 for row in metadata)
    ):
        raise ValueError("Legacy timeline cached coverage or payload bound is invalid")
    for row in metadata:
        ref = by_id[row[1]]
        if tuple(row[4:]) != (
            source.entity_id,
            mapping.id,
            mapping.tenant_id,
            expected_transaction,
            ref.property_name,
            ref.value_type,
        ):
            raise ValueError("Legacy timeline cache is outside its pinned source revision")
    check_cancel()
    rows = session.exec(
        select(Cache)
        .where(col(Cache.id).in_([row[0] for row in metadata]))
        .execution_options(populate_existing=True)
    ).all()
    if len(rows) != len(refs):
        raise ValueError("Legacy timeline cache disappeared during verification")
    spool.compare(identity, legacy_observations(rows, definitions, check_cancel=check_cancel))
    return [
        dict(
            kind="legacy_property",
            key=str(row.id),
            updated_at=row.updated_at.isoformat(),
            ref_id=str(row.ref_id),
            ref_updated_at=by_id[row.ref_id].updated_at.isoformat(),
            definition_fingerprint=row.definition_fingerprint,
        )
        for row in rows
    ]
