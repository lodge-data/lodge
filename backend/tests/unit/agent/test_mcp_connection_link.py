"""Connection links use checked projects and registered connector types."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.api.mcp import connection_link
from backend.api.mcp.tools import ToolArgumentError


@pytest.mark.asyncio
async def test_link_checks_project_and_provider(monkeypatch):
    project_id = uuid.uuid4()
    projects_tool, type_tool = object(), object()
    call = SimpleNamespace(
        tools={"list_projects": projects_tool, "get_connector_type": type_tool},
        granted_scopes=[],
        request=object(),
        authorization="Bearer key",
    )
    monkeypatch.setattr(connection_link, "visible_to", lambda *_: True)
    monkeypatch.setattr(
        connection_link,
        "request_public_origin_async",
        AsyncMock(return_value="https://lodge.example"),
    )
    request = AsyncMock(
        side_effect=[
            {"content": [{"text": json.dumps([{"id": str(project_id)}])}]},
            {"content": [{"text": "{}"}]},
        ]
    )
    monkeypatch.setattr(connection_link, "call_tool", request)
    result = await connection_link.connection_link(
        call,
        {
            "project_id": str(project_id),
            "connector_type": "google_drive",
        },
    )
    url = urlsplit(json.loads(result["content"][0]["text"])["url"])
    assert url.netloc == "lodge.example"
    assert url.path == f"/projects/{project_id}/research"
    assert parse_qs(url.query) == {
        "agent": ["closed"],
        "page": [f"/projects/{project_id}/connections?type=google_drive"],
    }
    assert request.await_count == 2
    assert request.await_args_list[1].args[1] == {"connector_type": "google_drive"}


@pytest.mark.asyncio
async def test_link_refuses_an_unlisted_project_before_looking_up_provider(monkeypatch):
    call = SimpleNamespace(
        tools={"list_projects": object(), "get_connector_type": object()},
        granted_scopes=[],
        request=object(),
        authorization="Bearer key",
    )
    monkeypatch.setattr(connection_link, "visible_to", lambda *_: True)
    request = AsyncMock(return_value={"content": [{"text": "[]"}]})
    monkeypatch.setattr(connection_link, "call_tool", request)
    with pytest.raises(ToolArgumentError, match="not visible"):
        await connection_link.connection_link(
            call,
            {
                "project_id": str(uuid.uuid4()),
                "connector_type": "google_drive",
            },
        )
    assert request.await_count == 1


def test_engagement_playbook_uses_the_connections_page():
    from backend.modules.agent_engagements.playbook import PLAYBOOK

    assert "/projects/{project_id}/connections?type={connector_type}" in PLAYBOOK
    assert "kind='connect'" not in PLAYBOOK
