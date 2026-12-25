"""Public clients that do not retry still get a documented, usable cold-start answer.

Generated SDKs and raw HTTP never retry, so the guarantee is the server's: a
first read of a shape waits for its build, and only a build that outlasts the
budget returns the 503 that the OpenAPI document describes. Both are exercised
here through the generated Python client riding the app's own TestClient (an
``httpx.Client``) and through raw HTTP.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend.api.ontology import entity_cohort
from backend.config import settings
from backend.modules.ontology.timeseries import summary_projection_wait
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import (
    CachedCohortIndex,
    SummaryCacheContext,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_GENERATED = Path(__file__).resolve().parents[4] / "sdks" / "generated" / "python"


@pytest.fixture
def generated_client(admin_client, monkeypatch):
    monkeypatch.syspath_prepend(str(_GENERATED))
    for name in [name for name in sys.modules if name.startswith("lodge_api_client")]:
        monkeypatch.delitem(sys.modules, name)
    from lodge_api_client import AuthenticatedClient

    client = AuthenticatedClient(base_url="http://testserver", token="unused")
    client.set_httpx_client(admin_client)
    return client


def _body():
    return {
        "entity_ids": [],
        "cohort": {"entity_type": "player", "view": "summary"},
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": ["points"],
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "timestamp_mode": "none",
            "include_source_refs": False,
            "projection": {"measures": ["entity_count"]},
        },
    }


def _cold(monkeypatch, *, builds_during_wait: bool):
    context = SummaryCacheContext("current-prefix", stable_prefix="shape-prefix", revision="rev")
    summary_request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    built = CachedCohortIndex(build_summary_index({}, summary_request), "rev", True)
    reads: list[int] = []

    def index(*_args, **_kwargs):
        reads.append(1)
        return built if builds_during_wait and len(reads) > 1 else None

    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 1)
    monkeypatch.setattr(summary_projection_wait, "_POLL_SECONDS", 0.05)
    monkeypatch.setattr(
        summary_projection_wait, "has_servable_projection", lambda _ctx: builds_during_wait
    )
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", index)


def test_generated_client_gets_the_result_of_the_build_it_triggered(
    generated_client, project, monkeypatch
):
    from lodge_api_client.api.ontology import get_entity_timeseries_snapshots_batch
    from lodge_api_client.models import SnapshotBatchRequest, TimeseriesSnapshotBatch

    _cold(monkeypatch, builds_during_wait=True)

    response = get_entity_timeseries_snapshots_batch.sync_detailed(
        client=generated_client,
        project_id=project.id,
        body=SnapshotBatchRequest.from_dict(_body()),
    )

    assert response.status_code == 200
    assert isinstance(response.parsed, TimeseriesSnapshotBatch)


def test_generated_client_receives_the_documented_retryable_503(
    generated_client, project, monkeypatch
):
    from lodge_api_client.api.ontology import get_entity_timeseries_snapshots_batch
    from lodge_api_client.models import SnapshotBatchRequest, SummaryProjectionRetryResponse

    _cold(monkeypatch, builds_during_wait=False)

    response = get_entity_timeseries_snapshots_batch.sync_detailed(
        client=generated_client,
        project_id=project.id,
        body=SnapshotBatchRequest.from_dict(_body()),
    )

    assert response.status_code == 503
    assert isinstance(response.parsed, SummaryProjectionRetryResponse)
    assert response.parsed.detail.code.value == "summary_projection_warming"
    assert response.parsed.detail.retry_after_seconds == 5
    assert response.headers["Retry-After"] == "5"


def test_raw_http_gets_the_same_machine_readable_503(admin_client, project, monkeypatch):
    _cold(monkeypatch, builds_during_wait=False)

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_body(),
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert response.json()["detail"]["code"] == "summary_projection_warming"


def test_the_503_is_documented_in_the_openapi_the_clients_are_generated_from(client):
    spec = client.get("/api/openapi.json").json()

    operation = spec["paths"]["/api/ontology/entities/timeseries-snapshot/batch"]["post"]
    schema = operation["responses"]["503"]["content"]["application/json"]["schema"]
    assert schema["$ref"].endswith("/SummaryProjectionRetryResponse")
