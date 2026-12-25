"""What a persona check's listed records are, read for the viewer, and how many changes wait.

Uses the coaching world of ``test_access_persona_checks``: linking Coach T to
a second athlete makes Theo's persona open one more athlete, a change nobody
approved.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.view_as import checks
from backend.modules.permissions.view_as.check_attention import (
    unapproved_by_project,
    unapproved_changes,
)
from backend.modules.permissions.view_as.check_records import describe_records
from backend.tests.integration.access.test_access_change_sets import _as_person, _run
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.integration.access.test_access_persona_checks import (
    _admin,
    _athlete_group,
    _link_second_athlete,
    _state,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    ask_about_every_change as ask_about_every_change,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    checked as checked,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    confirm_at_once as confirm_at_once,
)
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401


def _drifted(engine, owner_engine, f, ids):
    _link_second_athlete(engine, f, ids)
    _run(owner_engine)
    state = _state(owner_engine, f)
    assert state.status == "failing", state.result
    return state


def test_a_named_record_says_what_it_is_and_what_it_is_linked_to(engine, owner_engine, checked):
    f, ids, _ = checked
    state = _drifted(engine, owner_engine, f, ids)
    gained = ids["athletes"][1]

    with _as_person(engine, f) as session:
        records = describe_records(session, f.project, state.result)

    assert records[gained]["kind"] == "entity"
    assert records[gained]["readable"] is True
    assert records[gained]["name"] == "Athlete 2"
    # The relationship that moved access names the coach the athlete is linked to.
    assert "Coach T" in records[gained]["linked"]
    assert records[gained]["linked_total"] >= 1
    assert isinstance(records[gained]["properties"], dict)


def test_a_record_the_viewer_cannot_read_gets_no_detail(engine, owner_engine, checked):
    f, ids, _ = checked
    state = _drifted(engine, owner_engine, f, ids)
    hidden = ids["athletes"][2]
    # A result naming every athlete, read by Theo, who opens only the athletes Coach T manages.
    result = {
        **state.result,
        "drift": [
            {**state.result["drift"][0], "gained": [ids["athletes"][0], hidden]},
        ],
    }

    with (
        tenant_scope(f.tenant),
        principal_scope(AccessPrincipal("user", ids["theo"])),
        Session(engine) as session,
    ):
        records = describe_records(session, f.project, result)

    assert records[hidden] == {"kind": "entity", "readable": False}
    assert records[ids["athletes"][0]]["readable"] is True
    assert records[ids["athletes"][0]]["name"] == "Athlete 1"


def test_unapproved_changes_count_like_the_checks_screen_and_clear_on_accept(
    engine, owner_engine, checked
):
    f, ids, _ = checked
    state = _drifted(engine, owner_engine, f, ids)

    with Session(owner_engine) as session:
        assert unapproved_by_project(session, [f.project, uuid.uuid4()]) == {f.project: 1}
        checks.accept_drift(session, f.project, _admin(f), state.fingerprint)
        session.commit()
    with Session(owner_engine) as session:
        assert unapproved_by_project(session, [f.project]) == {}
    assert unapproved_changes(_state(owner_engine, f).result.get("drift")) == 0
    assert _athlete_group(state)
