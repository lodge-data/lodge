"""Rendered projections share only when the existing read fence permits it."""

from datetime import UTC, datetime

import pytest

from backend.api.ontology import entity_cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortIndex
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, _packed, _post
from backend.tests.integration.tabular.test_read_cache_cohort import cohort as cohort
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.worker_job_helpers import client as redis_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def summary_activity_redis():
    yield from redis_fixture.__wrapped__()


def test_projection_reuses_render_for_reordered_properties(
    admin_client, project, cohort, monkeypatch
):
    harness, person = cohort
    summary = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person.id), summary), "revision-1", True)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    body = {
        **BODY,
        "cohort": {"entity_type": "player", "view": "summary"},
        "property_names": ["points", "other"],
        "history_summary": summary.model_dump(mode="json"),
    }
    first = _post(admin_client, project, body)
    second = _post(admin_client, project, {**body, "property_names": ["other", "points"]})
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert harness.reads == 1
    assert len(harness.disclosures) == 2

    different = _post(admin_client, project, {**body, "property_names": ["points", "third"]})
    assert different.status_code == 200
    assert harness.reads == 2


def test_as_of_reuse_preserves_timestamp_disclosure_and_invalidation(
    admin_client, db_session, project, cohort, monkeypatch
):
    harness, person = cohort
    from backend.api.ontology.read_cache import ReadCacheLookup

    stores = []
    original_store = ReadCacheLookup._store

    def counted_store(self, *args):
        stores.append(self.identity)
        return original_store(self, *args)

    monkeypatch.setattr(ReadCacheLookup, "_store", counted_store)
    summary = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person.id), summary), "revision-1", True)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    body = {
        **BODY,
        "cohort": {"entity_type": "player", "view": "summary"},
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "projection": {"measures": ["entity_count"]},
        },
    }
    first = _post(admin_client, project, body)
    second_body = {**body, "as_of": "2025-12-30T00:00:00Z"}
    second = _post(admin_client, project, second_body, **{"If-None-Match": first.headers["etag"]})
    assert first.status_code == second.status_code == 200
    first_result, second_result = first.json(), second.json()
    first_result["as_of"] = second_result["as_of"]
    assert first_result == second_result
    assert second.json()["as_of"] == "2025-12-30T00:00:00Z"
    assert second.headers["etag"] != first.headers["etag"]
    assert harness.reads == 1
    assert len(stores) == 1  # the shared rendering is not stored once per timestamp
    assert len(harness.disclosures) == 2
    again = _post(admin_client, project, second_body, **{"If-None-Match": second.headers["etag"]})
    assert again.status_code == 304

    person.canonical_name = "Renamed"
    db_session.add(person)
    db_session.commit()
    commit_boundary(db_session)
    third = _post(admin_client, project, {**body, "as_of": "2025-12-29T00:00:00Z"})
    assert third.status_code == 200 and harness.reads == 2

    dimension = define_dimension(db_session, project, "visibility", ["staff"])
    restrict_entity(db_session, dimension, person.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    restricted = _post(admin_client, project, {**body, "as_of": "2025-12-28T00:00:00Z"})
    assert restricted.status_code == 200 and harness.reads == 3
    assert restricted.json()["summary_index"]["measures"]["entity_count"] == 0


def test_open_projection_reuse_records_each_authorized_caller(
    client, db_session, project, normal_user, cohort, monkeypatch
):
    import uuid

    from backend.api.ontology import entity_read_recorder
    from backend.models.access.users import User
    from backend.modules.permissions import add_member
    from backend.tests.conftest import _token_for
    from backend.tests.support.guest_access import owner_role

    harness, person = cohort
    other = User(
        tenant_id=project.tenant_id,
        email=f"projection-open-{uuid.uuid4().hex}@example.test",
        display_name="Another reader",
    )
    db_session.add(other)
    db_session.flush()
    with owner_role(db_session):
        for user in (normal_user, other):
            add_member(db_session, project_id=project.id, user_id=user.id, role="viewer")
    tokens = [_token_for(normal_user), _token_for(other)]
    db_session.commit()
    commit_boundary(db_session)
    summary = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person.id), summary), "revision-1", True)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    actors = []
    monkeypatch.setattr(
        entity_read_recorder,
        "record_entity_content_disclosure",
        lambda _session, _request, _project, user, **_kwargs: actors.append(user.user_id),
    )
    body = {
        **BODY,
        "cohort": {"entity_type": "player", "view": "summary"},
        "history_summary": summary.model_dump(mode="json"),
    }
    first = _post(client, project, body, Authorization=f"Bearer {tokens[0]}")
    second = _post(
        client,
        project,
        {**body, "as_of": "2025-12-30T00:00:00Z"},
        Authorization=f"Bearer {tokens[1]}",
    )
    assert first.status_code == second.status_code == 200
    assert harness.reads == 1
    assert actors == [str(normal_user.id), str(other.id)]


def test_cached_responses_keep_their_summary_active(
    admin_client, project, cohort, monkeypatch, summary_activity_redis
):
    import time
    import uuid

    from backend.modules.ontology.timeseries import summary_read_activity
    from backend.modules.ontology.timeseries.summary_subset_index import LAST_READ_INDEX

    harness, person = cohort
    shape = uuid.uuid4().hex
    monkeypatch.setattr(summary_read_activity, "cache_client", lambda: summary_activity_redis)

    def register(*_args, **_kwargs):
        summary_activity_redis.zadd(LAST_READ_INDEX, {shape: time.time()})
        summary_read_activity.note_shape(shape)

    monkeypatch.setattr(entity_cohort, "register_summary_shape", register)
    summary = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person.id), summary), "revision-1", True)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    body = {
        **BODY,
        "cohort": {"entity_type": "player", "view": "summary"},
        "property_names": ["points", "other"],
        "history_summary": summary.model_dump(mode="json"),
    }
    first = _post(admin_client, project, body)
    assert first.status_code == 200 and harness.reads == 1
    summary_activity_redis.zadd(LAST_READ_INDEX, {shape: time.time() - 90_000})
    second_body = {**body, "property_names": ["other", "points"]}
    second = _post(admin_client, project, second_body)
    assert second.status_code == 200 and harness.reads == 1
    assert summary_activity_redis.zscore(LAST_READ_INDEX, shape) > time.time() - 5
    summary_activity_redis.zadd(LAST_READ_INDEX, {shape: time.time() - 90_000})
    third = _post(admin_client, project, second_body, **{"If-None-Match": second.headers["etag"]})
    assert third.status_code == 304 and harness.reads == 1
    assert summary_activity_redis.zscore(LAST_READ_INDEX, shape) > time.time() - 5

    # Entries produced before activity associations existed are rebound once.
    associations = list(summary_activity_redis.scan_iter(match=summary_read_activity._PREFIX + "*"))
    if associations:
        summary_activity_redis.delete(*associations)
    fourth = _post(admin_client, project, second_body, **{"If-None-Match": second.headers["etag"]})
    assert fourth.status_code == 200 and harness.reads == 2
    assert summary_activity_redis.zscore(LAST_READ_INDEX, shape) > time.time() - 5
