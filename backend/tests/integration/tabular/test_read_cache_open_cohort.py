"""Shared cohort responses require open inputs and a current policy fence."""

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event

import pytest
from sqlalchemy import text

from backend.api.ontology import (
    cohort_singleflight,
    entity_batch,
    entity_cohort,
    read_cache_refresh,
)
from backend.models.access.users import User
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortIndex
from backend.tests.api.conftest import metered_app as metered_app
from backend.tests.api.conftest import publisher as publisher
from backend.tests.api.conftest import visitor as visitor
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, _packed, _post
from backend.tests.integration.tabular.test_read_cache_cohort import cohort as cohort
from backend.tests.integration.tabular.test_read_cache_open_page import (
    _policy_commit_boundary,
    _private_document,
)
from backend.tests.integration.tabular.test_read_cache_refresh import _specs
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PROJECTION_BODY = {
    **BODY,
    "cohort": {"entity_type": "player", "view": "summary"},
    "history_summary": {
        "start": "2025-01-01T00:00:00Z",
        "end": "2025-12-31T00:00:00Z",
        "anchor_property": "points",
        "projection": {"measures": ["entity_count", "observation_count"]},
    },
}


@pytest.fixture
def projection(cohort, monkeypatch):
    harness, person = cohort
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count", "observation_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person.id), request), "revision-1", True)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    return harness, person


def test_unrelated_private_document_does_not_prevent_shared_projection(
    admin_client, db_session, project, projection
):
    harness, _ = projection
    _private_document(db_session, project)
    first = _post(admin_client, project, PROJECTION_BODY)
    again = _post(admin_client, project, PROJECTION_BODY)
    assert first.status_code == again.status_code == 200
    assert first.content == again.content
    assert first.json()["effective_limit"] == 1
    assert "etag" in first.headers and harness.reads == 1


def test_concurrent_cold_route_shares_computation_and_records_both_reads(
    admin_client, project, projection, monkeypatch
):
    harness, _ = projection
    started, waiting, release = Event(), Event(), Event()
    original = entity_batch.read_timeseries_summary_cohort

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    def blocked_read(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(cohort_singleflight, "Future", TrackingFuture)
    monkeypatch.setattr(entity_batch, "read_timeseries_summary_cohort", blocked_read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_post, admin_client, project, PROJECTION_BODY)
        try:
            assert started.wait(5)
            second = pool.submit(_post, admin_client, project, PROJECTION_BODY)
            assert waiting.wait(5)
        finally:
            release.set()
        first_response, second_response = first.result(), second.result()
    assert first_response.status_code == second_response.status_code == 200
    assert first_response.content == second_response.content
    assert harness.reads == 1
    assert len(harness.disclosures) == 2


def test_authorized_viewers_share_projection_but_outsider_is_refused(
    admin_client, user_client, db_session, project, normal_user, projection
):
    from backend.modules.permissions import add_member
    from backend.tests.conftest import _token_for

    harness, _ = projection
    _private_document(db_session, project)
    second = User(
        email="second-summary-viewer@example.test",
        display_name="Second",
        tenant_id=project.tenant_id,
    )
    outsider = User(
        email="summary-outsider@example.test", display_name="Outside", tenant_id=project.tenant_id
    )
    db_session.add_all([second, outsider])
    db_session.flush()
    for user in (normal_user, second):
        add_member(
            db_session,
            project_id=project.id,
            user_id=user.id,
            role="viewer",
            added_by=project.owner_id,
        )
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    first = _post(user_client, project, PROJECTION_BODY)
    other = _post(
        admin_client, project, PROJECTION_BODY, Authorization=f"Bearer {_token_for(second)}"
    )
    denied = _post(
        admin_client, project, PROJECTION_BODY, Authorization=f"Bearer {_token_for(outsider)}"
    )
    assert first.status_code == other.status_code == 200 and first.content == other.content
    assert denied.status_code in {403, 404}
    assert harness.reads == 1


@pytest.mark.parametrize("restriction", ["record", "field", "aggregate"])
def test_new_restriction_disables_shared_projection(
    user_client, db_session, project, normal_user, projection, restriction
):
    from backend.modules.permissions import add_member

    harness, person = projection
    person_id = person.id
    _private_document(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    first = _post(user_client, project, PROJECTION_BODY)
    assert first.status_code == 200 and first.json()["effective_limit"] == 1
    keys = define_dimension(db_session, project, "summary_restriction", ["staff"])
    if restriction == "record":
        restrict_entity(db_session, keys, person_id, "staff")
    elif restriction == "field":
        protect_property(db_session, keys, person_id, "points", "staff")
    else:
        restrict_operation(db_session, keys, "entity", person_id, "aggregate", "staff")
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    second = _post(user_client, project, PROJECTION_BODY)
    assert second.status_code == 200 and second.json()["effective_limit"] == 0
    assert "etag" not in second.headers and harness.reads == 2


def test_public_projection_rechecks_embed_access(
    publisher, visitor, db_session, project, projection
):
    from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish

    harness, person = projection
    person_id = person.id
    keys, _ = _private_document(db_session, project)
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    url = f"/api/public-apps/{token}/ontology/entities/timeseries-snapshot/batch"
    first = visitor.post(url, json=PROJECTION_BODY)
    second = visitor.post(url, json=PROJECTION_BODY)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content and first.json()["effective_limit"] == 1
    assert harness.reads == 1
    restrict_operation(db_session, keys, "entity", person_id, "embed", "staff")
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    restricted = visitor.post(url, json=PROJECTION_BODY)
    assert restricted.status_code == 200 and restricted.json()["effective_limit"] == 0
    assert harness.reads == 2


def test_missing_policy_trigger_disables_shared_projection(
    admin_client, db_session, project, projection
):
    harness, _ = projection
    _private_document(db_session, project)
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    with owner_role(db_session):
        db_session.execute(
            text("ALTER TABLE access_rules DISABLE TRIGGER lodge_network_analysis_update")
        )
    first = _post(admin_client, project, PROJECTION_BODY)
    second = _post(admin_client, project, PROJECTION_BODY)
    assert first.status_code == second.status_code == 200
    assert "etag" not in first.headers and "etag" not in second.headers
    assert harness.reads == 2
    db_session.rollback()


def test_private_profile_disables_shared_projection(admin_client, db_session, project, projection):
    harness, person = projection
    keys, _ = _private_document(db_session, project)
    profile = EntityProfile(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_id=person.id,
        display_name="Private name",
        source_fingerprint="f" * 64,
    )
    db_session.add(profile)
    db_session.flush()
    restrict_record(db_session, keys, "entity_profiles", profile.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    first = _post(admin_client, project, PROJECTION_BODY)
    second = _post(admin_client, project, PROJECTION_BODY)
    assert first.status_code == second.status_code == 200
    assert "etag" not in first.headers and "etag" not in second.headers
    assert harness.reads == 2


@pytest.mark.parametrize("change", ["policy", "sources"])
def test_refresh_skips_when_inputs_change_during_computation(
    admin_client, db_session, project, projection, monkeypatch, change
):
    harness, person = projection
    person_id = person.id
    keys, _ = _private_document(db_session, project)
    assert _post(admin_client, project, PROJECTION_BODY).status_code == 200
    spec = _specs()[0]
    harness.revision = "revision-2"
    original = read_cache_refresh.read_timeseries_summary_cohort

    def change_policy(session, **kwargs):
        result = original(session=session, **kwargs)
        if change == "policy":
            restrict_operation(session, keys, "entity", person_id, "aggregate", "staff")
            session.execute(text("SET ROLE NONE"))
        else:
            harness.revision = "revision-3"
        return result

    monkeypatch.setattr(read_cache_refresh, "read_timeseries_summary_cohort", change_policy)
    with owner_role(db_session):
        outcome = read_cache_refresh.refresh_one(db_session, spec)
    assert outcome == read_cache_refresh.SKIPPED
    assert store.read_entry(spec["identity"], spec["fence"]) is not None
