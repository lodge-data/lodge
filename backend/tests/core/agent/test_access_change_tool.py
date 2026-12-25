"""``manage_record_access``: the in-app agent drafts access changes, never applies them."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import HTTPException

from backend.core.agent import access_change_tool
from backend.core.agent.access_change_tool import AccessChangeTool
from backend.core.agent.permissions import SESSION
from backend.core.agent.tool_authority import TOOL_DOMAIN_CAPABILITIES
from backend.core.auth.base import AuthUser

PROJECT = uuid.uuid4()
CHANGE = uuid.uuid4()
DRAFT = {
    "title": "Coaches see their own athletes",
    "operations": [{"op": "delete_rule", "rule_id": str(uuid.uuid4())}],
}


def _user(*, admin: bool) -> AuthUser:
    return AuthUser(
        user_id=str(uuid.uuid4()), email="a@example.com", display_name="A", is_admin=admin
    )


def _run(tool: AccessChangeTool, tool_input: dict):
    return asyncio.run(tool.execute(tool_input))


@pytest.fixture
def calls(monkeypatch):
    seen: list[tuple] = []
    sets = access_change_tool.change_sets
    who = access_change_tool.who_sees_what

    def record(name, result):
        def call(*args, **kwargs):
            seen.append((name, args, kwargs))
            return result(*args, **kwargs) if callable(result) else result

        return call

    monkeypatch.setattr(sets, "get_access_setup", record("setup", {"dimensions": []}))
    monkeypatch.setattr(sets, "check_draft", record("check", {"valid": True}))
    monkeypatch.setattr(sets, "save_draft", record("save", ({"id": str(CHANGE)}, True)))
    monkeypatch.setattr(sets, "get_access_change", record("change", {"id": str(CHANGE)}))
    monkeypatch.setattr(who, "explain_change_for_person", record("person", {"records": []}))
    monkeypatch.setattr(who, "explain_change_for_record", record("record", {"people": []}))
    return seen


def test_tool_is_reviewed_and_only_session_scoped():
    tool = AccessChangeTool(project_id=PROJECT, auth_user=_user(admin=True))
    assert TOOL_DOMAIN_CAPABILITIES["manage_record_access"] == frozenset({"agent.use"})
    assert tool.mutation_kind({"action": "draft"}) == SESSION
    actions = tool.schema()["parameters"]["properties"]["action"]["enum"]
    assert not {"approve", "reject", "revert"} & set(actions)


def test_person_without_the_capability_is_refused(calls, monkeypatch):
    # This person may read access rules but not change them.
    monkeypatch.setattr(
        access_change_tool,
        "has_tenant_capability",
        lambda user, capability: capability == "access.rules.read",
    )
    tool = AccessChangeTool(project_id=PROJECT, auth_user=_user(admin=False))
    assert _run(tool, {"action": "get_setup"}) == {"dimensions": []}
    calls.clear()
    result = _run(tool, {"action": "draft", "draft": DRAFT})
    assert "access.rules.write" in result["error"]
    assert calls == []
    assert "error" in _run(
        AccessChangeTool(project_id=PROJECT, auth_user=None), {"action": "get_setup"}
    )


def test_unknown_action_is_refused(calls):
    tool = AccessChangeTool(project_id=PROJECT, auth_user=_user(admin=True))
    assert "action must be one of" in _run(tool, {"action": "approve"})["error"]
    assert calls == []


def test_actions_reach_the_route_functions(calls):
    user = _user(admin=True)
    tool = AccessChangeTool(project_id=PROJECT, auth_user=user)
    assert _run(tool, {"action": "get_setup"}) == {"dimensions": []}
    assert _run(tool, {"action": "validate", "draft": DRAFT}) == {"valid": True}
    assert _run(tool, {"action": "draft", "draft": DRAFT}) == {
        "change": {"id": str(CHANGE)},
        "created": True,
    }
    _run(tool, {"action": "get_change", "change_id": str(CHANGE)})
    _run(
        tool,
        {"action": "explain_person", "change_id": str(CHANGE), "principal_id": "u1", "limit": 5},
    )
    record_id = uuid.uuid4()
    _run(tool, {"action": "explain_record", "change_id": str(CHANGE), "record_id": str(record_id)})

    by_name = {name: (args, kwargs) for name, args, kwargs in calls}
    save_args = by_name["save"][0]
    assert save_args[0] == PROJECT and save_args[2] is user and save_args[3] == "in_app_agent"
    assert by_name["change"][0] == (PROJECT, CHANGE)
    assert by_name["person"][0] == (PROJECT, CHANGE, "user", "u1")
    assert by_name["person"][1]["limit"] == 5
    assert by_name["record"][0] == (PROJECT, CHANGE, record_id)


def test_errors_come_back_as_plain_results(calls, monkeypatch):
    tool = AccessChangeTool(project_id=PROJECT, auth_user=_user(admin=True))

    def conflict(*_args, **_kwargs):
        raise HTTPException(status_code=409, detail="The preview of this change is not ready.")

    monkeypatch.setattr(access_change_tool.change_sets, "get_access_change", conflict)
    result = _run(tool, {"action": "get_change", "change_id": str(CHANGE)})
    assert result["status"] == 409 and "not ready" in result["error"]
    assert "error" in _run(tool, {"action": "draft", "draft": {"operations": "nope"}})
    assert "error" in _run(tool, {"action": "get_change", "change_id": "not-a-uuid"})


def test_who_sees_what_waits_for_the_live_read(monkeypatch):
    tool = AccessChangeTool(project_id=PROJECT, auth_user=_user(admin=True))
    job = uuid.uuid4()
    states = iter(["queued", "running", "succeeded"])
    started: list = []

    def start(project_id, request, *, user):
        started.append(request)
        return {"job_id": str(job)}

    monkeypatch.setattr(access_change_tool.who_sees_what, "start_who_sees_what", start)
    monkeypatch.setattr(
        access_change_tool.who_sees_what,
        "get_who_sees_what",
        lambda project_id, job_id, *, user: {"job_id": str(job_id), "status": next(states)},
    )
    monkeypatch.setattr(access_change_tool, "POLL_SECONDS", 0)
    result = _run(tool, {"action": "who_sees_what", "change_id": str(CHANGE)})
    assert result["status"] == "succeeded"
    assert started[0].change_set_id == CHANGE and started[0].view == "summary"


def test_who_sees_what_says_when_it_is_still_running(monkeypatch):
    tool = AccessChangeTool(project_id=PROJECT, auth_user=_user(admin=True))
    monkeypatch.setattr(
        access_change_tool.who_sees_what,
        "start_who_sees_what",
        lambda project_id, request, *, user: {"job_id": str(CHANGE)},
    )
    monkeypatch.setattr(
        access_change_tool.who_sees_what,
        "get_who_sees_what",
        lambda project_id, job_id, *, user: {"job_id": str(job_id), "status": "running"},
    )
    monkeypatch.setattr(access_change_tool, "POLL_SECONDS", 0)
    monkeypatch.setattr(access_change_tool, "WHO_SEES_WHAT_WAIT_SECONDS", 0)
    result = _run(tool, {"action": "who_sees_what"})
    assert result["status"] == "running" and "Still running" in result["note"]


def test_bad_who_sees_what_request_is_refused():
    tool = AccessChangeTool(project_id=PROJECT, auth_user=_user(admin=True))
    result = _run(tool, {"action": "who_sees_what", "view": "person"})
    assert "exactly one person" in result["error"]
