"""Superseded mapping versions remain evidence, not live time-series inputs."""

import uuid
from datetime import datetime, timedelta

import pytest
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.modules.ontology.timeseries import snapshot
from backend.modules.ontology.timeseries.cache_read import cached_points, load_cached_series
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.source_refs import list_entity_timeseries_refs
from tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = pytest.mark.integration


def duplicate_mapping(session, project, monkeypatch):
    _, source, coverage, original, _ = prepare(session, project, monkeypatch)
    definition = session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == original.id
        )
    ).one()
    original.status = "superseded"
    current = TabularOntologyMapping(
        **{**original.model_dump(), "id": uuid.uuid4(), "version": 2, "status": "active"}
    )
    session.add_all([original, current])
    session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=current.id,
        datatable_id=current.datatable_id,
        schema_fingerprint=current.schema_fingerprint,
        status="completed",
    )
    session.add(run)
    session.flush()
    for model, row, extra in (
        (EntityTimeSeriesPropertyDefinition, definition, {}),
        (EntityTimeSeriesSourceRef, source, {}),
        (EntityTimeSeriesSourceRefCoverage, coverage, {"materialization_run_id": run.id}),
    ):
        session.refresh(row)
        session.add(
            model(**{**row.model_dump(), "id": uuid.uuid4(), "mapping_id": current.id, **extra})
        )
    session.commit()
    rebuild_cache_for_mapping(
        session, mapping_id=current.id, tenant_id=project.tenant_id, now=utcnow()
    )
    session.commit()
    refs = list_entity_timeseries_refs(
        session, entity_ids=[source.entity_id], project_id=project.id, tenant_id=project.tenant_id
    )[source.entity_id]
    return source, refs


def test_snapshot_and_history_read_only_the_active_mapping_version(
    db_session, project, monkeypatch
):
    source, refs = duplicate_mapping(db_session, project, monkeypatch)
    assert len(refs) == 1

    def unexpected_scan(*args, **kwargs):
        pytest.fail("Equivalent current source is already cached")

    monkeypatch.setattr(snapshot, "query_datatable", unexpected_scan)
    monkeypatch.setattr(snapshot, "load_cached_series", unexpected_scan)
    result = snapshot.read_entity_timeseries_snapshot(
        db_session,
        entity=db_session.get(Entity, source.entity_id),
        tenant_id=project.tenant_id,
        as_of=datetime(2023, 2, 1),
    )
    assert len(result.values) == 1
    assert result.values[0].value == 3.0
    assert result.values[0].source_count == 1
    assert result.values[0].last_observed_at == datetime(2023, 3, 1)
    points = cached_points(
        db_session,
        refs=refs,
        start=datetime(2023, 1, 1),
        end=datetime(2023, 4, 1),
        granularity="raw",
        limit=10,
    )
    assert [point["value"] for point in points] == [3.0, 9.0]
    assert {point["source_ref_id"] for point in points} == {str(refs[0].id)}


def test_reuse_does_not_hide_a_newer_source_reference(db_session, project, monkeypatch):
    source, _ = duplicate_mapping(db_session, project, monkeypatch)
    source.updated_at = utcnow() + timedelta(seconds=5)
    db_session.add(source)
    db_session.commit()
    refs = list_entity_timeseries_refs(
        db_session,
        entity_ids=[source.entity_id],
        project_id=project.id,
        tenant_id=project.tenant_id,
    )[source.entity_id]
    loaded = load_cached_series(db_session, refs=refs)
    assert len(loaded) == 1
    assert all(ref.mapping_id != source.mapping_id for ref in refs if ref.id in loaded)
