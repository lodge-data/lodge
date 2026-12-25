"""The two routes whose access population deliberately MOVED, not just renamed.

Sixteen gate migrations before these two left ``route_population_baseline.txt``
untouched, which was the proof they were renames. These two change it, one in
each direction, so they get behavioural tests rather than a static claim. Tests
that authenticate only as an admin cannot notice that ordinary members were
locked out.

Both tests are written to FAIL on pristine main. That is the point: a test that
passes before and after proves nothing about a population change.

``project_role_labels.storage_project_role`` is the fact that makes both cases
counter-intuitive: ``member``, ``viewer`` and ``editor`` all map to the stored
role ``"viewer"``, so "viewer" is not a read-only tier, it is the storage role of
every ordinary project member. A stored ``"editor"`` row exists but is rare --
only the access-request approval path and ``scripts/seed.py`` ever write one.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.geo_space_time_searches import GeoSpaceTimeSearchRun
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = pytest.mark.integration


def _member(db_session: Session, project: Project, user: User, role: str) -> None:
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(db_session, key=role, tenant_id=None),
        )
    )
    db_session.commit()


def _run_owned_by(db_session: Session, project: Project, owner: User) -> GeoSpaceTimeSearchRun:
    """A queued space-time search belonging to ``owner``.

    ``project_branch_id`` is left unset so it matches the ambient branch, and the
    status is ``queued`` so the cancel is a real state change rather than a no-op
    on an already-terminal run.
    """
    run = GeoSpaceTimeSearchRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        created_by=owner.id,
        request={
            "polygon": {"type": "Polygon", "coordinates": []},
            "start": "2026-08-12T00:00:00+00:00",
            "end": "2026-08-12T01:00:00+00:00",
            "granularity": "raw",
        },
        status="queued",
        progress={"stage": "queued", "completed": 0, "total": 0},
    )
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)
    return run


# --------------------------------------------------------------------------
# geo space-time search cancel: WIDENED, because the old gate was a bug
# --------------------------------------------------------------------------
# Creating and reading a search both require ontology.data.read (any member), so
# the editor gate on cancel stranded an ordinary member's own background job:
# they could start it and watch it, and not stop it.


def test_a_member_can_cancel_the_search_they_started(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """Fails on main with 404: the editor gate refused the run's own owner."""
    _member(db_session, project, normal_user, "viewer")
    run = _run_owned_by(db_session, project, normal_user)

    response = user_client.post(f"/api/network/geo/space-time-search/{run.id}/cancel")

    assert response.status_code == 200, response.text
    db_session.refresh(run)
    assert run.status == "cancelled"
    assert run.cancel_requested_at is not None


def test_a_member_still_cannot_cancel_someone_elses_search(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """Widening the gate must not widen who can affect another user's work.

    Ownership is the real authority on this route and it is unchanged: the
    ``run.created_by`` check still 404s, and 404 rather than 403 keeps the
    anti-enumeration shape the rest of the project surface uses.
    """
    _member(db_session, project, normal_user, "viewer")
    run = _run_owned_by(db_session, project, admin_user)

    response = user_client.post(f"/api/network/geo/space-time-search/{run.id}/cancel")

    assert response.status_code == 404, response.text
    db_session.refresh(run)
    assert run.status == "queued"
    assert run.cancel_requested_at is None


def test_a_non_member_cannot_cancel_even_their_own_search(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """No membership row: the capability gate is what refuses, before ownership."""
    run = _run_owned_by(db_session, project, normal_user)

    assert (
        user_client.post(f"/api/network/geo/space-time-search/{run.id}/cancel").status_code == 404
    )


# --------------------------------------------------------------------------
# put_name_rules: NARROWED, to match the agent path and the catalog
# --------------------------------------------------------------------------
# ontology.identity_resolution.configure is govern grade. The agent tool for the
# same operation (core/agent/resolution_name_rule_tools.py) has always required
# exactly this capability, so before this change the HTTP route was the looser of
# the two paths to one act.

_NAME_RULES_PATH = "/api/admin/entity-resolution-name-rules"


def _batch(project: Project) -> dict:
    return {
        "project_id": str(project.id),
        "entity_type_name": "person",
        "changes": [{"name": "j smith", "decision": "same"}],
        "approved_via": "human",
    }


def test_a_stored_editor_can_no_longer_approve_name_rules(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """Fails on main with a non-404: the editor role gate admitted this caller.

    A name rule declares that two spellings denote one thing and the resolution
    run obeys it without adjudication, so it reshapes whose records merge across
    the whole project. The catalog calls that govern; so does the agent tool.
    """
    _member(db_session, project, normal_user, "editor")

    response = user_client.put(_NAME_RULES_PATH, json=_batch(project))

    assert response.status_code == 404, response.text


def test_an_ordinary_member_can_no_longer_approve_name_rules(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """The stored role every ordinary member actually gets."""
    _member(db_session, project, normal_user, "viewer")

    assert user_client.put(_NAME_RULES_PATH, json=_batch(project)).status_code == 404


def test_a_project_admin_still_passes_the_name_rules_gate(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """The control: without this, a route that refused EVERYONE would look correct.

    Asserts only that the caller gets PAST authorization, not that the batch
    applies -- the rule body depends on entity-type state this test does not set
    up, and pinning that here would couple an access test to name-rule
    internals. 404 is the gate's refusal, so "not 404" is the gate passing.
    """
    _member(db_session, project, normal_user, "admin")

    response = user_client.put(_NAME_RULES_PATH, json=_batch(project))

    assert response.status_code != 404, response.text


def test_a_missing_project_is_404_for_an_admin_too(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """Anti-enumeration: a project admin on one project learns nothing about another."""
    _member(db_session, project, normal_user, "admin")
    body = _batch(project) | {"project_id": str(uuid.uuid4())}

    assert user_client.put(_NAME_RULES_PATH, json=body).status_code == 404


# --------------------------------------------------------------------------
# The disclosure the widening exposed, and the reason it had to be closed here
# --------------------------------------------------------------------------
# cancel RETURNS the run. It used to return `run.results` through the raw
# `_space_time_run_response`, while the read route returns it through
# `_visible_space_time_run_response` (which reapplies current object policy) and
# behind `verify_project_export_controls`. So a POST to .../cancel on an
# already-succeeded run was an unfiltered read of the full result set. That
# predates this branch, but it was reachable only by admin in practice -- the
# widening is what would have handed it to every project member, which is what
# obliges this change to fix it rather than note it.


def test_cancel_rechecks_record_access_on_the_results_it_returns(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """A succeeded run's results come back access-filtered, not raw.

    The run records a candidate entity this caller may not read now. The read
    route would filter it; cancel must not be the loophole.
    """
    from backend.models.knowledge.entities import Entity
    from backend.tests.support.guest_access import define_dimension, restrict_entity

    _member(db_session, project, normal_user, "viewer")
    denied = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name="Restricted Vessel",
        entity_type="vessel",
    )
    db_session.add(denied)
    db_session.commit()
    db_session.refresh(denied)
    # The fixture session cannot reload a record it may no longer read.
    db_session.expunge(denied)
    defined = define_dimension(db_session, project, "clearance", ["vessels"])
    restrict_entity(db_session, defined, denied.id, "vessels")
    db_session.commit()

    run = _run_owned_by(db_session, project, normal_user)
    run.status = "succeeded"
    run.candidate_entity_ids = [str(denied.id)]
    run.results = [
        {
            "entity_id": str(denied.id),
            "entity_name": "Restricted Vessel",
            "entity_type": "vessel",
            "intervals": [],
        }
    ]
    db_session.add(run)
    db_session.commit()

    response = user_client.post(f"/api/network/geo/space-time-search/{run.id}/cancel")

    assert response.status_code == 200, response.text
    body = response.json()
    # The member holds ontology.data.read but not the record's key, so the
    # hidden entity must not appear in any field of the payload.
    assert body["results"] == []
    assert body["entity_ids"] == []
    assert body["count"] == 0
    assert str(denied.id) not in response.text
    assert "Restricted Vessel" not in response.text
