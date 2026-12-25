"""The ordinary cohort endpoint enforces source-field restrictions on real data."""

from contextlib import contextmanager

import pytest
from sqlalchemy import select

from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.timeseries import summary_integrity
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.integration.misc.test_summary_subset_equivalence import (  # noqa: F401
    PROPERTIES,
    published,
)
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_operation
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.worker_job_helpers import client as redis_client_fixture
from backend.workers import summary_integrity as worker

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def redis_backend():
    yield from redis_client_fixture.__wrapped__()


def test_paged_cohort_does_not_expose_a_source_field_denied_for_aggregation(
    client,
    db_session,
    project,
    normal_user,
    published,  # noqa: F811
    monkeypatch,
    redis_backend,
):
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    source = (
        db_session.execute(
            select(EntityTimeSeriesSourceRef).order_by(EntityTimeSeriesSourceRef.entity_id)
        )
        .scalars()
        .first()
    )
    assert source is not None
    entity_id = str(source.entity_id)
    keys = define_dimension(db_session, project, "analysis", ["staff"])
    restrict_operation(
        db_session, keys, "entity", source.entity_id, "aggregate", "staff", property_name="points"
    )
    db_session.commit()
    commit_boundary(db_session)
    redis_client = redis_backend

    @contextmanager
    def system_session():
        with owner_role(db_session):
            yield db_session

    monkeypatch.setattr(summary_integrity, "cache_client", lambda: redis_client)
    monkeypatch.setattr(worker, "cache_client", lambda: redis_client)
    monkeypatch.setattr(worker.runtime, "get_session", system_session)
    monkeypatch.setattr(worker.verify_summary_integrity, "send", worker.verify_summary_integrity.fn)
    body = {
        "entity_ids": [],
        "cohort": {"entity_type": "person", "view": "summary", "limit": 5},
        "as_of": "2026-07-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": PROPERTIES,
        "history_summary": {
            "start": "2025-08-01T00:00:00Z",
            "end": "2026-07-31T00:00:00Z",
            "anchor_property": "season",
            "group_by": ["team", "season"],
            "timestamp_mode": "none",
            "include_source_refs": True,
        },
    }
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}

    def post():
        return client.post(
            "/api/ontology/entities/timeseries-snapshot/batch",
            params={"project_id": str(project.id)},
            json=body,
            headers=headers,
        )

    warming = post()
    assert warming.status_code == 503, warming.text
    assert warming.json()["detail"]["code"] == "summary_projection_warming"
    items = []
    while True:
        response = post()
        assert response.status_code == 200, response.text
        data = response.json()
        items.extend(data["items"])
        if not data["has_more"]:
            break
        body["cohort"]["cursor"] = data["next_cursor"]
    target = next(item for item in items if item["entity_id"] == entity_id)
    assert target["summaries"]
    assert all("points" not in summary["values"] for summary in target["summaries"])
    assert any("minutes" in summary["values"] for summary in target["summaries"])
    assert len(items) == 20

    # A changed owner field policy during the read must abort before disclosure.
    from backend.api.ontology import entity_cohort

    body["cohort"]["cursor"] = None
    original = entity_cohort.visible_timeseries_property_names
    checks = []

    def changed_policy(*args, **kwargs):
        checks.append(1)
        visible = original(*args, **kwargs)
        return visible if len(checks) == 1 else {}

    monkeypatch.setattr(entity_cohort, "visible_timeseries_property_names", changed_policy)
    response = post()
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "summary_projection_warming"


def test_aggregate_only_table_field_does_not_hide_its_readable_snapshot(
    user_client,
    db_session,
    project,
    normal_user,
    published,  # noqa: F811
    monkeypatch,
):
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    source = db_session.execute(select(EntityTimeSeriesSourceRef)).scalars().first()
    assert source is not None
    keys = define_dimension(db_session, project, "aggregate_only", ["staff"])
    restrict_operation(
        db_session,
        keys,
        "datatable",
        source.datatable_id,
        "aggregate",
        "staff",
        property_name="points",
    )
    db_session.commit()
    commit_boundary(db_session)
    body = {
        "entity_ids": [str(source.entity_id)],
        "as_of": "2026-07-31T00:00:00Z",
        "include_snapshot": True,
        "property_names": PROPERTIES,
        "history_summary": {
            "start": "2025-08-01T00:00:00Z",
            "end": "2026-07-31T00:00:00Z",
            "anchor_property": "season",
            "group_by": ["team", "season"],
            "timestamp_mode": "none",
            "include_source_refs": False,
        },
    }
    response = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=body,
    )
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert "points" in {value["property_name"] for value in item["values"]}
    assert item["summaries"]
    assert all("points" not in summary["values"] for summary in item["summaries"])

    from backend.modules.ontology.timeseries import source_ref_access

    original = source_ref_access.admitted_property_refs
    aggregate_checks = []

    def revoke_during_read(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs["operation"] == "aggregate":
            aggregate_checks.append(1)
            if len(aggregate_checks) == 2:
                return {owner: [] for owner in result}
        return result

    monkeypatch.setattr(source_ref_access, "admitted_property_refs", revoke_during_read)
    raced = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=body,
    )
    assert raced.status_code == 503, raced.text
    assert raced.json()["detail"]["code"] == "summary_projection_warming"
