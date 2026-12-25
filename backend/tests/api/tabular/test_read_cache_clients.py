"""A stored response reads identically from raw HTTP and from both Python SDKs."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.read_cache.identity import gzip_etag
from backend.tests.conftest import _token_for
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, URL, Harness
from backend.tests.integration.tabular.test_read_cache_page import PARAMS, _seed

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

REPO = Path(__file__).resolve().parents[4]
GENERATED = REPO / "sdks" / "generated" / "python"
HANDWRITTEN = REPO / "sdks" / "python"


@pytest.fixture
def sdks():
    sys.path[:0] = [GENERATED.as_posix(), HANDWRITTEN.as_posix()]
    try:
        yield
    finally:
        for path in (GENERATED.as_posix(), HANDWRITTEN.as_posix()):
            sys.path.remove(path)
        for name in [m for m in sys.modules if m.startswith(("lodge_api_client", "lodge_sdk"))]:
            del sys.modules[name]


def _instants(value: Any) -> Any:
    """``value`` with each ``*_at`` text as a moment: the typed SDK spells UTC ``+00:00``."""
    if isinstance(value, list):
        return [_instants(item) for item in value]
    if isinstance(value, dict):
        return {
            key: datetime.fromisoformat(item)
            if key.endswith("_at") and isinstance(item, str)
            else _instants(item)
            for key, item in value.items()
        }
    return value


def _hand_written(client: TestClient, user: User, project: Project):
    from lodge_sdk import LodgeClient

    sdk = LodgeClient(
        base_url="http://testserver",
        api_key=_token_for(user),
        transport=client._transport,  # noqa: SLF001
    )
    return sdk.ontology(project.id)


def test_pages_read_the_same_from_raw_http_and_both_sdks_on_a_miss_and_on_a_hit(
    sdks, admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    from lodge_api_client import Client
    from lodge_api_client.api.ontology.query_entities import sync_detailed

    _seed(db_session, project)
    generated = Client(base_url="http://testserver").set_httpx_client(admin_client)
    reads = _hand_written(admin_client, admin_user, project)
    params = {"project_id": str(project.id), **PARAMS}

    def read_all() -> tuple[Any, Any, Any]:
        raw = admin_client.get("/api/ontology/entities/page", params=params)
        typed = sync_detailed(
            client=generated,
            project_id=project.id,
            entity_type=PARAMS["entity_type"],
            fields=PARAMS["fields"],
            order_by=PARAMS["order_by"],
            limit=PARAMS["limit"],
        )
        page = reads.list_entities(
            entity_type=PARAMS["entity_type"],
            fields=PARAMS["fields"],
            order_by=PARAMS["order_by"],
            limit=PARAMS["limit"],
        )
        return raw, typed, page

    miss = read_all()
    hit = read_all()

    assert hit[0].headers["etag"] == gzip_etag(miss[0].headers["etag"])
    assert hit[0].content == miss[0].content
    for raw, typed, page in (miss, hit):
        assert typed.status_code == 200
        assert _instants(typed.parsed.to_dict()["items"]) == _instants(raw.json()["items"])
        assert page["items"] == raw.json()["items"]
        assert page["has_more"] == raw.json()["has_more"]
    assert hit[1].parsed.to_dict() == miss[1].parsed.to_dict()
    assert hit[2] == miss[2]


def test_cohort_summaries_read_the_same_from_raw_http_and_both_sdks_on_a_miss_and_on_a_hit(
    sdks,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lodge_api_client import Client
    from lodge_api_client.api.ontology.get_entity_timeseries_snapshots_batch import sync_detailed
    from lodge_api_client.models.snapshot_batch_request import SnapshotBatchRequest

    person = _seed(db_session, project)["Ada"]
    harness = Harness(monkeypatch, person)
    generated = Client(base_url="http://testserver").set_httpx_client(admin_client)
    reads = _hand_written(admin_client, admin_user, project)

    def read_all() -> tuple[Any, Any, Any]:
        raw = admin_client.post(URL, params={"project_id": str(project.id)}, json=BODY)
        typed = sync_detailed(
            client=generated, body=SnapshotBatchRequest.from_dict(BODY), project_id=project.id
        )
        summary = reads.query_entities_time_series_summary(
            entity_type="player",
            property_names=["points"],
            fields=["position"],
            history_summary=BODY["history_summary"],
        )
        return raw, typed, summary

    miss = read_all()
    hit = read_all()

    # Raw HTTP and both SDKs normalise to one request, so they share one stored entry.
    assert harness.reads == 1
    assert hit[0].headers["etag"] == gzip_etag(miss[0].headers["etag"])
    assert hit[0].content == miss[0].content
    for raw, typed, summary in (miss, hit):
        assert typed.status_code == 200
        assert _instants(typed.parsed.to_dict()["items"]) == _instants(raw.json()["items"])
        assert summary["items"][0]["entity_id"] == raw.json()["items"][0]["entity_id"]
    assert hit[1].parsed.to_dict() == miss[1].parsed.to_dict()
    assert hit[2] == miss[2]
