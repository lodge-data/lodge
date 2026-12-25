"""Stored timeline values and bounded matrix repair use exact source evidence."""

from contextlib import contextmanager
from uuid import uuid4

import pyarrow as pa
import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("corrupt", [False, True])
def test_real_copy_matrix_compares_to_source_without_rewriting(
    db_session, project, monkeypatch, tmp_path, corrupt
):
    import json

    from sqlmodel import select

    from backend.models.base import utcnow
    from backend.models.tables.entity_timeseries_cache import (
        EntityTimeSeriesCache,
        EntityTimeSeriesSourceCache,
    )
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesPropertyDefinition
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
        collect_timeline_evidence,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
        timeline_digest_spool,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
        legacy_observations,
        matrix_observations,
    )
    from backend.modules.ontology.timeseries import cache_normalized
    from backend.modules.ontology.timeseries.cache_source import identity_key
    from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
    from backend.tests.integration.tabular.test_normalized_timeseries_cache import prepare

    table, source, _, mapping, _ = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
    if corrupt:
        matrix.value_number = [[3.0, 10.0, 7.0]]
        db_session.add(matrix)
        db_session.commit()
    definitions = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).all()
    db_session.refresh(matrix)
    before = matrix.model_dump()
    audit = {}

    def batches():
        with cache_normalized.mapped_source() as arrow:
            yield arrow
            audit.update(complete=True, matching_rows=arrow.num_rows)

    with timeline_digest_spool(
        tmp_path / "proof", max_rows=100, max_bytes=1024**2, check_cancel=lambda: None
    ) as proof:
        collect_timeline_evidence(
            batches(),
            table=table,
            definitions=definitions,
            identity_columns=sorted(source.identity_filter),
            spool=proof,
            source_audit=audit,
            check_cancel=lambda: None,
        )
        identity = json.dumps(
            identity_key(source.identity_filter, sorted(source.identity_filter)),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        property_caches = db_session.exec(
            select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
        ).all()
        assert (
            proof.compare(
                identity,
                legacy_observations(property_caches, definitions, check_cancel=lambda: None),
            )
            == 3
        )
        observations = matrix_observations(matrix, definitions, check_cancel=lambda: None)
        if corrupt:
            with pytest.raises(ValueError, match="differ"):
                proof.compare(identity, observations)
            assert proof.failed
        else:
            assert proof.compare(identity, observations) == 3
            assert proof.require_coverage() == {"identities": 1, "observations": 3}
    db_session.refresh(matrix)
    assert matrix.model_dump() == before
    assert not db_session.dirty


@pytest.mark.parametrize(
    "damage",
    [
        None,
        "identity",
        "transaction",
        "definition",
        "value",
        "missing",
        "tenant",
        "empty",
        "legacy",
        "legacy_definition",
        "legacy_identity",
        "legacy_transaction",
        "legacy_value",
        "legacy_missing",
        "legacy_budget",
        "legacy_cancel",
        "coexist",
        "coexist_value",
        "coexist_missing",
        "filtered",
        "filter_value",
        "filter_type",
        "filter_missing",
        "filter_extra",
    ],
)
def test_locked_database_verifier_binds_current_source(
    db_session, project, monkeypatch, tmp_path, damage
):
    from sqlmodel import select

    from backend.models.base import utcnow
    from backend.models.tables.entity_timeseries_cache import (
        EntityTimeSeriesCache,
        EntityTimeSeriesSourceCache,
    )
    from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesPropertyDefinition
    from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_cache import (
        verify_normalized_timeline_source,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
        collect_timeline_evidence,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
        timeline_digest_spool,
    )
    from backend.modules.ontology.timeseries import cache_normalized
    from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
    from backend.tests.integration.tabular.test_normalized_timeseries_cache import prepare

    table, source, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    if damage in {"filtered", "filter_value", "filter_type", "filter_missing", "filter_extra"}:
        mapping.mapping_config = {**mapping.mapping_config, "row_filter": {"isoffense": False}}
        source.identity_filter = {**source.identity_filter, "isoffense": False}
        original_mapped_source = cache_normalized.mapped_source

        @contextmanager
        def filtered_source(*args, **kwargs):
            with original_mapped_source(*args, **kwargs) as arrow:
                yield arrow.append_column("isoffense", pa.array([False] * arrow.num_rows))

        monkeypatch.setattr(cache_normalized, "mapped_source", filtered_source)
        db_session.add(mapping)
    source.identity_filter_key = _identity_filter_key(source.identity_filter)
    db_session.add(source)
    db_session.commit()
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    expected_transaction, expected_fingerprint = (
        table.live_transaction_id,
        source.definition_fingerprint,
    )
    definitions = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).all()
    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
    legacy = bool(damage and damage.startswith(("legacy", "coexist")))
    if legacy:
        definition = definitions[0]
        ref = EntityTimeSeriesPropertyRef(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            datatable_id=table.id,
            entity_id=source.entity_id,
            materialization_run_id=coverage.materialization_run_id,
            property_name=definition.property_name,
            timestamp_column=definition.timestamp_column,
            value_column=definition.value_column,
            value_type=definition.value_type,
            identity_filter=source.identity_filter,
            identity_filter_key=source.identity_filter_key,
        )
        db_session.add(ref)
        db_session.flush()
        cache = db_session.exec(
            select(EntityTimeSeriesCache).where(EntityTimeSeriesCache.source_ref_id == source.id)
        ).one()
        cache.ref_id, cache.source_ref_id, cache.definition_fingerprint = ref.id, None, None
        if damage == "legacy_definition":
            ref.value_column = "wrong"
        elif damage == "legacy_identity":
            ref.identity_filter = {"playerid": 2}
        elif damage == "legacy_transaction":
            cache.source_transaction_id = uuid4()
        elif damage in {"legacy_value", "coexist_value"}:
            cache.value_number = [3.0, 10.0, 7.0]
        db_session.add(ref)
        db_session.add(cache)
        if damage in {"legacy_missing", "coexist_missing"}:
            db_session.delete(cache)
        if not damage.startswith("coexist"):
            db_session.delete(matrix)
    if damage in {"filter_value", "filter_type", "filter_missing", "filter_extra"}:
        filters = dict(source.identity_filter)
        if damage == "filter_missing":
            filters.pop("isoffense")
        elif damage == "filter_extra":
            filters["extra"] = False
        else:
            filters["isoffense"] = True if damage == "filter_value" else 0
        source.identity_filter = filters
        source.identity_filter_key = _identity_filter_key(filters)
    if damage == "identity":
        source.identity_filter_key = "wrong"
    elif damage == "transaction":
        expected_transaction = uuid4()
    elif damage == "definition":
        matrix.definition_fingerprint = "a" * 64
    elif damage == "value":
        matrix.value_number = [[3.0, 10.0, 7.0]]
    elif damage == "tenant":
        matrix.tenant_id = uuid4()
    elif damage == "empty":
        matrix.observed_at = []
    elif damage == "missing":
        db_session.delete(matrix)
    if damage != "missing" and not legacy:
        db_session.add(matrix)
    db_session.add(source)
    db_session.commit()
    audit = {}

    def batches():
        with cache_normalized.mapped_source() as arrow:
            yield arrow
            audit.update(complete=True, matching_rows=arrow.num_rows)

    with timeline_digest_spool(
        tmp_path / "proof", max_rows=100, max_bytes=1024**2, check_cancel=lambda: None
    ) as proof:
        collect_timeline_evidence(
            batches(),
            table=table,
            definitions=definitions,
            identity_columns=["playerid"],
            spool=proof,
            source_audit=audit,
            check_cancel=lambda: None,
        )
        kwargs = dict(
            mapping=mapping,
            table=table,
            source_id=source.id,
            expected_transaction=expected_transaction,
            expected_fingerprint=expected_fingerprint,
            spool=proof,
            check_cancel=lambda: None,
        )
        if damage in {"legacy_budget", "legacy_cancel"}:
            from sqlalchemy import text

            from backend.modules.ontology.tabular_mapping.materialization import (
                recovery_timeline_pack as packing,
            )

            stored = text(
                "SELECT to_jsonb(c),ctid::text FROM entity_timeseries_cache c "
                "WHERE mapping_id=:mapping ORDER BY id"
            )
            before = db_session.execute(stored, {"mapping": mapping.id}).all()
            cancelled = []

            def cancel_after_insert():
                if (
                    damage == "legacy_cancel"
                    and db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
                    is not None
                ):
                    cancelled.append(True)
                    raise RuntimeError("cancelled after matrix insert")

            budget = packing.TimelinePackBudget(
                max_matrices=1, max_cells=2 if damage == "legacy_budget" else 3
            )
            with pytest.raises((ValueError, RuntimeError), match="budget|cancelled"):
                packing.verify_and_pack_timeline_source(
                    db_session, budget=budget, **{**kwargs, "check_cancel": cancel_after_insert}
                )
            assert proof.failed
            assert bool(cancelled) == (damage == "legacy_cancel")
            assert db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at")) is None
            assert db_session.execute(stored, {"mapping": mapping.id}).all() == before
            assert not db_session.dirty and not db_session.new
            return
        if damage not in {None, "missing", "legacy", "filtered", "coexist"}:
            with pytest.raises(ValueError):
                verify_normalized_timeline_source(db_session, **kwargs)
            assert proof.failed
        else:
            result = verify_normalized_timeline_source(db_session, **kwargs)
            assert len(result["revisions"]) == (1 if damage in {"missing", "legacy"} else 2)
            assert proof.require_coverage() == {"identities": 1, "observations": 3}
            if damage in {None, "legacy", "coexist"}:
                from backend.modules.ontology.tabular_mapping.materialization import (
                    recovery_timeline_pack as packing,
                )

                before_arrays = [
                    row.model_dump()
                    for row in db_session.exec(
                        select(EntityTimeSeriesCache).where(
                            EntityTimeSeriesCache.mapping_id == mapping.id
                        )
                    ).all()
                ]
                budget = packing.TimelinePackBudget(max_matrices=1, max_cells=3)
                packed = packing.verify_and_pack_timeline_source(
                    db_session, budget=budget, **kwargs
                )
                assert packed["matrix_inserted"] == (damage == "legacy")
                assert budget.matrices == int(damage == "legacy")
                assert (
                    packing.verify_and_pack_timeline_source(db_session, budget=budget, **kwargs)[
                        "matrix_inserted"
                    ]
                    is False
                )
                after_arrays = [
                    row.model_dump()
                    for row in db_session.exec(
                        select(EntityTimeSeriesCache).where(
                            EntityTimeSeriesCache.mapping_id == mapping.id
                        )
                    ).all()
                ]
                assert after_arrays == before_arrays
        assert not db_session.dirty
