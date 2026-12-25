"""Merged timelines order mixed source timestamps as UTC instants."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import backend.modules.ontology.timeseries.service as service
import backend.modules.ontology.timeseries.source_ref_access as access

pytestmark = pytest.mark.unit


def test_read_merges_naive_and_offset_sources_before_applying_limit(monkeypatch):
    entity = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    refs = [
        SimpleNamespace(
            id=uuid.uuid4(),
            datatable_id=uuid.uuid4(),
            timestamp_column="time",
            value_column="value",
            value_type="number",
        )
        for _ in range(2)
    ]
    monkeypatch.setattr(service, "source_owners", lambda *a, **k: {entity.id: {entity.id}})
    monkeypatch.setattr(service, "list_entity_timeseries_refs", lambda *a, **k: {entity.id: refs})
    monkeypatch.setattr(access, "assert_refs_current", lambda *a, **k: None)
    direct = SimpleNamespace(
        id=uuid.uuid4(),
        value_type="number",
        value=3,
        valid_from=datetime(2026, 1, 1, 0, tzinfo=timezone(timedelta(hours=2))),
        valid_to=None,
        observed_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(service, "list_direct_observations", lambda *a, **k: [direct])
    by_table = {
        refs[0].datatable_id: {"timestamp": datetime(2026, 1, 1, 0), "value": 1},
        refs[1].datatable_id: {
            "timestamp": datetime(2025, 12, 31, 18, tzinfo=timezone(timedelta(hours=-5))),
            "value": 2,
        },
    }
    monkeypatch.setattr(
        service,
        "_read_ref_batch",
        lambda *a, refs, **k: ([by_table[refs[0].datatable_id]], False),
    )

    result = service.read_entity_timeseries(
        None,
        entity=entity,
        property_name="value",
        tenant_id=None,
        start=datetime(2025, 12, 30, tzinfo=timezone.utc),
        end=datetime(2026, 1, 3, tzinfo=timezone.utc),
        limit=2,
    )

    assert result.source_kind == "mixed"
    assert result.truncated is True
    assert [point["value"] for point in result.points] == [3.0, 2]
    assert result.points[0]["observation_id"] == direct.id
