"""A cohort read whose group filters can never be satisfied is rejected, not registered."""

from __future__ import annotations

import pytest

from backend.api.ontology import entity_cohort

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _request(group_by: list[str]):
    return {
        "entity_ids": [],
        "cohort": {
            "entity_type": "player",
            "view": "summary",
            "group_filters": {"team": ["7"]},
        },
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": ["points"],
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "group_by": group_by,
            "timestamp_mode": "none",
            "include_source_refs": False,
            "value_fields": ["numeric_count", "sum"],
        },
    }


def test_group_filter_outside_group_by_is_422_and_registers_nothing(
    admin_client, project, monkeypatch
) -> None:
    registered: list[object] = []
    monkeypatch.setattr(
        entity_cohort, "register_summary_shape", lambda *a, **k: registered.append(k)
    )

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(group_by=[]),
    )

    assert response.status_code == 422, response.text
    assert "Cohort group filters must also be summary group properties" in response.text
    assert registered == []
