"""Related projection requests reuse only visibility protected by the live fence."""

from datetime import UTC, datetime

import pytest

from backend.api.ontology import entity_cohort
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortIndex
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, _packed, _post
from backend.tests.integration.tabular.test_read_cache_cohort import cohort as cohort
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_projection_reuses_visibility_across_requests_and_invalidates_on_entity_write(
    admin_client, db_session, project, cohort, monkeypatch
):
    # Keep this test focused on the visibility cache rather than a rendered hit.
    from backend.api.ontology import entity_cohort_dispatch

    monkeypatch.setattr(entity_cohort_dispatch, "read_render", lambda *_a: None)
    harness, person = cohort
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person.id), request), "revision-1", True)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: index)
    calls = []
    original = EntityVisibility.projection_rows

    def counted(self):
        calls.append(len(self.params.get("entity_ids", [])))
        return original(self)

    monkeypatch.setattr(EntityVisibility, "projection_rows", counted)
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
    second = _post(admin_client, project, {**body, "as_of": "2025-12-30T00:00:00Z"})
    assert first.status_code == second.status_code == 200
    assert first.json()["summary_index"] == second.json()["summary_index"]
    assert harness.reads == 2
    assert calls == [1]

    person.canonical_name = "Renamed"
    db_session.add(person)
    db_session.commit()
    commit_boundary(db_session)
    third = _post(admin_client, project, {**body, "as_of": "2025-12-29T00:00:00Z"})
    assert third.status_code == 200
    assert calls == [1, 1]

    # Once a record becomes restricted the invariant proof disappears, so no
    # earlier open-project visibility may be reused.
    dimension = define_dimension(db_session, project, "visibility", ["staff"])
    restrict_entity(db_session, dimension, person.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    restricted = _post(admin_client, project, {**body, "as_of": "2025-12-28T00:00:00Z"})
    assert restricted.status_code == 200
    assert calls == [1, 1, 1]
    assert restricted.json()["summary_index"]["measures"]["entity_count"] == 0


def test_restricted_readers_never_share_projection_visibility(
    client, db_session, project, normal_user, cohort, monkeypatch
):
    import uuid

    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.models.access.users import User
    from backend.modules.permissions import add_member
    from backend.tests.conftest import _token_for
    from backend.tests.support.guest_access import grant_principal, owner_role

    _, person = cohort
    person_id = person.id
    privileged = User(
        tenant_id=project.tenant_id,
        email=f"projection-{uuid.uuid4().hex}@example.test",
        display_name="Granted reader",
    )
    db_session.add(privileged)
    db_session.flush()
    with owner_role(db_session):
        for user in (normal_user, privileged):
            add_member(db_session, project_id=project.id, user_id=user.id, role="viewer")
    dimension = define_dimension(db_session, project, "visibility", ["staff"])
    restrict_entity(db_session, dimension, person_id, "staff")
    grant_principal(db_session, dimension, AccessPrincipal("user", str(privileged.id)), "staff")
    privileged_token = _token_for(privileged)
    normal_token = _token_for(normal_user)
    db_session.commit()
    commit_boundary(db_session)
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    index = CachedCohortIndex(build_summary_index(_packed(person_id), request), "revision-1", True)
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
    granted = _post(client, project, body, Authorization=f"Bearer {privileged_token}")
    denied = _post(
        client,
        project,
        {**body, "as_of": "2025-12-30T00:00:00Z"},
        Authorization=f"Bearer {normal_token}",
    )
    assert granted.status_code == denied.status_code == 200
    assert granted.json()["summary_index"]["measures"]["entity_count"] == 1
    assert denied.json()["summary_index"]["measures"]["entity_count"] == 0
