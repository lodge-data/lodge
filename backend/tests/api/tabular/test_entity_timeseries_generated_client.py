"""The columnar summary wire is a typed OpenAPI response the generated client parses."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

GENERATED = Path(__file__).resolve().parents[4] / "sdks" / "generated" / "python"


@pytest.fixture
def generated():
    sys.path.insert(0, str(GENERATED))
    try:
        yield
    finally:
        sys.path.remove(GENERATED.as_posix())
        for name in [m for m in sys.modules if m.startswith("lodge_api_client")]:
            del sys.modules[name]


def test_generated_python_client_reads_columnar_summaries(
    generated, admin_client, db_session, project, admin_user
):
    person = _seed_players(db_session, project)["Ada"]
    insert_entity_timeseries_observation(
        db_session,
        entity=person,
        property_name="points",
        observed_at=datetime(2025, 1, 1, tzinfo=UTC),
        value=5,
        value_type="number",
        evidence="Observed outcome",
        actor_id=admin_user.id,
    )
    db_session.commit()

    from lodge_api_client import Client
    from lodge_api_client.api.ontology.get_entity_timeseries_snapshots_batch import sync_detailed
    from lodge_api_client.models.snapshot_batch_request import SnapshotBatchRequest

    body = SnapshotBatchRequest.from_dict(
        {
            "entity_ids": [str(person.id)],
            "as_of": "2026-06-01T00:00:00Z",
            "property_names": ["points"],
            "include_snapshot": False,
            "history_summary": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-01-31T00:00:00Z",
                "anchor_property": "points",
                "wire_format": "columnar",
                "value_fields": ["numeric_count", "sum", "first", "last"],
            },
        }
    )
    client = Client(base_url="http://testserver").set_httpx_client(admin_client)

    response = sync_detailed(client=client, body=body, project_id=project.id)

    assert response.status_code == 200, response.content
    parsed = response.parsed
    assert parsed.summary_format.version == 3
    assert parsed.summary_format.groups == [[]]
    assert parsed.summary_format.property_names == ["points"]
    assert parsed.summary_format.value_fields == ["numeric_count", "sum", "first", "last"]
    summary = parsed.items[0].summaries[0]
    assert summary == [None, 0, 1, [0], [5]]
