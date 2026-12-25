"""Certify existing packed values without rewriting observations or completing runs."""

from datetime import datetime

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.base import utcnow
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache as Cache
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache as Matrix
from backend.models.tables.entity_timeseries_cache_reuse import EntityTimeSeriesCacheReuse as Reuse
from backend.models.tables.tabular_ontology import EntityTabularContribution as Contribution
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef as Source
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesSourceRefCoverage as Coverage,
)
from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
    equivalent_value_definitions,
)
from backend.modules.ontology.timeseries.cache_completion import (
    CACHE_COMPLETION,
    cache_completion_current,
)

_PAGE = 128
_SCOPE = ("mapping_id", "datatable_id", "project_id", "tenant_id", "project_branch_id")


def _require_publication(mapping, table, publication, run):
    expected = (
        mapping.id,
        table.id,
        mapping.project_id,
        mapping.tenant_id,
        mapping.project_branch_id,
    )
    if any(tuple(getattr(item, key) for key in _SCOPE) != expected for item in (publication, run)):
        raise ValueError("Cache reuse runs are outside the mapping scope")
    if (
        mapping.datatable_id != table.id
        or (table.project_id, table.tenant_id) != (mapping.project_id, mapping.tenant_id)
        or table.archived_at is not None
        or table.live_transaction_id is None
        or any(
            item.source_transaction_id != table.live_transaction_id for item in (publication, run)
        )
        or any(item.schema_fingerprint != mapping.schema_fingerprint for item in (publication, run))
        or publication.status != "completed"
        or publication.completed_at is None
        or publication.failed_row_count
        or publication.failures
        or not cache_completion_current(mapping, publication)
    ):
        raise ValueError("Cache reuse requires complete publication of the same immutable inputs")
    proof = publication.execution_options[CACHE_COMPLETION]
    try:
        verified = _as_utc(datetime.fromisoformat(proof["verified_at"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Cache publication has no valid verification timestamp") from exc
    if verified > _as_utc(publication.completed_at):
        raise ValueError("Cache publication timestamp is outside its completed run")
    return proof, verified


def publish_cache_reuse(
    session,
    *,
    mapping,
    table,
    run,
    publication,
    previous_properties,
    phase_checkpoint,
    progress_callback=None,
):
    """Publish exact cache revisions through a leased, cancellable recovery worker.

    Source identity keys are the immutable upsert identity of normalized refs.
    The canonical payload, original reference creation, cache scope, and prior
    publication must all agree; matching definition hashes alone are insufficient.
    Each page is independently valid. Only the caller's full output verifier may
    subsequently certify a materialization baseline.
    """
    if phase_checkpoint is None or run.lease_token is None:
        raise ValueError("Cache reuse requires a leased, cancellable worker")
    current = mapping.mapping_config.get("time_series_properties", [])
    before = definition_fingerprint(previous_properties)
    after = definition_fingerprint(current)
    if not equivalent_value_definitions(
        previous_properties, current, previous_fingerprint=before, current_fingerprint=after
    ):
        raise ValueError("Timeline value definitions changed; existing values cannot be certified")
    properties = {item["property"]: item["value_type"] for item in current}
    groups = {}
    for item in sorted(current, key=lambda item: item["property"]):
        groups.setdefault(item["timestamp_column"], []).append(
            (item["property"], item["value_type"])
        )
    cursor = None
    checked = certificates = 0
    while True:
        phase_checkpoint()
        session.refresh(mapping, with_for_update=True)
        session.refresh(table, with_for_update=True)
        proof, published_at = _require_publication(mapping, table, publication, run)
        if (
            definition_fingerprint(mapping.mapping_config.get("time_series_properties", []))
            != after
        ):
            raise ValueError("Timeline definitions changed during reuse verification")
        coverage = session.exec(
            select(Coverage).where(
                Coverage.mapping_id == mapping.id,
                exact_branch_scope_clause(Coverage),
                Coverage.project_id == mapping.project_id,
                col(Coverage.tenant_id).is_not_distinct_from(mapping.tenant_id),
            )
        ).one_or_none()
        if (
            coverage is None
            or coverage.materialization_run_id is None
            or coverage.definition_fingerprint != after
            or coverage.definition_count != len(properties)
            or proof.get("refs_checked") != coverage.source_count * len(properties)
            or proof.get("matrix_rows_checked") != coverage.source_count * len(groups)
            or proof.get("refs_reused", 0) + proof.get("rows_written", 0) != proof["refs_checked"]
            or proof.get("matrix_rows_reused", 0) + proof.get("matrix_rows_written", 0)
            != proof["matrix_rows_checked"]
        ):
            raise ValueError("Published cache coverage does not match current source coverage")
        query = (
            select(Source)
            .where(
                Source.mapping_id == mapping.id,
                exact_branch_scope_clause(Source),
                Source.project_id == mapping.project_id,
                col(Source.tenant_id).is_not_distinct_from(mapping.tenant_id),
            )
            .order_by(Source.id)
            .limit(_PAGE)
            .with_for_update()
        )
        if cursor is not None:
            query = query.where(Source.id > cursor)
        sources = session.exec(query).all()
        if not sources:
            if checked != coverage.source_count:
                raise ValueError("Source coverage changed during cache reuse verification")
            return certificates
        source_by_id = {source.id: source for source in sources}
        bindings = set(
            session.exec(
                select(Contribution.entity_id, Contribution.row_key).where(
                    Contribution.mapping_id == mapping.id,
                    Contribution.datatable_id == table.id,
                    Contribution.source_transaction_id == table.live_transaction_id,
                    Contribution.project_id == mapping.project_id,
                    col(Contribution.tenant_id).is_not_distinct_from(mapping.tenant_id),
                    exact_branch_scope_clause(Contribution),
                    col(Contribution.entity_id).in_([source.entity_id for source in sources]),
                    col(Contribution.relationship_id).is_(None),
                    col(Contribution.error).is_(None),
                )
            ).all()
        )
        for source in sources:
            if (
                source.datatable_id != table.id
                or source.definition_fingerprint != after
                or sorted(source.identity_filter)
                != sorted(mapping.mapping_config["identity_columns"])
                or source.identity_filter_key != _identity_filter_key(source.identity_filter)
                or (source.entity_id, _row_key(table.id, source.identity_filter)) not in bindings
                or _as_utc(source.created_at) > published_at
            ):
                raise ValueError("Source identity was not covered by the previous publication")
        values = {}
        for model, keys, expected_keys in (
            (Cache, (Cache.property_name, Cache.value_type), set(properties.items())),
            (Matrix, (Matrix.timestamp_column,), {(stamp,) for stamp in groups}),
        ):
            rows = session.exec(
                select(
                    model.source_ref_id,
                    model.entity_id,
                    model.mapping_id,
                    model.tenant_id,
                    model.source_transaction_id,
                    model.definition_fingerprint,
                    model.updated_at,
                    *keys,
                ).where(model.source_ref_id.in_(source_by_id))
            ).all()
            seen = {source.id: set() for source in sources}
            for row in rows:
                source = source_by_id[row.source_ref_id]
                key = tuple(row[-len(keys) :])
                if key not in expected_keys or key in seen[source.id]:
                    raise ValueError("Cache property coverage differs from the value definition")
                seen[source.id].add(key)
                if (
                    (row.entity_id, row.mapping_id, row.tenant_id)
                    != (source.entity_id, mapping.id, mapping.tenant_id)
                    or row.source_transaction_id != table.live_transaction_id
                    or row.definition_fingerprint not in {before, after}
                ):
                    raise ValueError("Cached values have different scope or immutable inputs")
                if row.definition_fingerprint == after and _as_utc(row.updated_at) >= _as_utc(
                    source.updated_at
                ):
                    continue
                if not _as_utc(source.created_at) <= _as_utc(row.updated_at) <= published_at:
                    raise ValueError("Cached revision was not covered by the completed publication")
                identity = (source.id, row.definition_fingerprint, _as_utc(row.updated_at))
                values[identity] = dict(
                    source_ref_id=source.id,
                    cache_fingerprint=row.definition_fingerprint,
                    cache_updated_at=row.updated_at,
                    definition_fingerprint=after,
                    source_transaction_id=table.live_transaction_id,
                    source_updated_at=source.updated_at,
                    identity_filter_key=source.identity_filter_key,
                    verified_at=utcnow(),
                    materialization_run_id=run.id,
                )
            if any(found != expected_keys for found in seen.values()):
                raise ValueError("Missing cached values cannot be certified without rebuilding")
        if values:
            existing = session.exec(
                select(Reuse).where(Reuse.source_ref_id.in_(source_by_id))
            ).all()
            for saved in existing:
                identity = (
                    saved.source_ref_id,
                    saved.cache_fingerprint,
                    _as_utc(saved.cache_updated_at),
                )
                expected = values.get(identity)
                if expected is None:
                    continue
                if any(
                    getattr(saved, field) != expected[field]
                    for field in (
                        "definition_fingerprint",
                        "source_transaction_id",
                        "identity_filter_key",
                    )
                ) or _as_utc(saved.source_updated_at) != _as_utc(expected["source_updated_at"]):
                    raise ValueError("Existing reuse evidence covers a different source revision")
            certificates += len(
                session.execute(
                    insert(Reuse)
                    .values(list(values.values()))
                    .on_conflict_do_nothing()
                    .returning(Reuse.source_ref_id)
                ).all()
            )
        checked += len(sources)
        cursor = sources[-1].id
        if progress_callback is not None:
            progress_callback("verifying_existing_timeline_values", checked, coverage.source_count)
