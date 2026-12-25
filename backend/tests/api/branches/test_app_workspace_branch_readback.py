"""Reading an app workspace back on the branch it was edited on, over REST and MCP."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.app_workspaces.ide_filesystem import canonical_package_json
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    ORIGIN,
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]

_BASE = "/api/app-workspaces"
_FILES = {
    # Canonical already, so a changed-files edit does not rewrite it.
    "package.json": canonical_package_json(None, {"react": "19.2.5", "react-dom": "19.2.5"}),
    "src/main.tsx": "import App from './App';\nconsole.log(App);\n",
    "src/App.tsx": "export default function App() {\n  return <main>one</main>;\n}\n",
    "src/util.ts": "export const util = 1;\n",
}
_FIRST = (
    "--- a/src/App.tsx\n+++ b/src/App.tsx\n@@ -1,3 +1,3 @@\n"
    " export default function App() {\n-  return <main>one</main>;\n"
    "+  return <main>two</main>;\n }\n"
)
# Context taken from the first patch's result: it applies only on top of it.
_SECOND = (
    "--- a/src/App.tsx\n+++ b/src/App.tsx\n@@ -1,3 +1,3 @@\n"
    " export default function App() {\n-  return <main>two</main>;\n"
    "+  return <main>three</main>;\n }\n"
)


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"readback-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _assert_branch_readback(
    call: Any, workspace_id: str, branch_id: str, *, main_files: dict[str, str]
) -> None:
    """Patch twice on the branch and read back through both read routes.

    ``call(method, path, branch_id, body=None, query=None)`` returns
    ``(status, json_body)`` for one request, with the branch header when
    ``branch_id`` is set.
    """

    status, first = call(
        "PATCH",
        f"{_BASE}/{workspace_id}",
        branch_id,
        body={"expected_revision": 1, "patch": _FIRST},
    )
    assert status == 200, first
    assert first["revision"] == 2
    assert first["changed_files"] == {"src/App.tsx": len(first["source_files"]["src/App.tsx"])}
    # The caller keeps addressing the workspace by the id it already holds.
    assert first["id"] == workspace_id

    status, read = call("GET", f"{_BASE}/{workspace_id}", branch_id)
    assert status == 200, read
    assert read["id"] == workspace_id
    assert read["revision"] == 2
    assert "<main>two</main>" in read["source_files"]["src/App.tsx"]

    status, single = call(
        "GET", f"{_BASE}/{workspace_id}/files", branch_id, query={"path": "src/App.tsx"}
    )
    assert status == 200, single
    assert single["workspace_id"] == workspace_id
    assert single["revision"] == 2
    assert "<main>two</main>" in single["content"]

    status, second = call(
        "PATCH",
        f"{_BASE}/{workspace_id}",
        branch_id,
        body={"expected_revision": 2, "patch": _SECOND},
    )
    assert status == 200, second
    assert second["revision"] == 3
    assert "<main>three</main>" in second["source_files"]["src/App.tsx"]

    status, single = call(
        "GET", f"{_BASE}/{workspace_id}/files", branch_id, query={"path": "src/App.tsx"}
    )
    assert status == 200, single
    assert single["revision"] == 3
    assert "<main>three</main>" in single["content"]

    status, main = call("GET", f"{_BASE}/{workspace_id}", None)
    assert status == 200, main
    assert main["revision"] == 1
    assert main["source_files"] == main_files


def _assert_noop_patch_says_so(call: Any, workspace_id: str, branch_id: str | None) -> None:
    status, current = call("GET", f"{_BASE}/{workspace_id}", branch_id)
    assert status == 200, current
    line = current["source_files"]["src/util.ts"].rstrip()
    noop = f"--- a/src/util.ts\n+++ b/src/util.ts\n@@ -1 +1 @@\n-{line}\n+{line}\n"
    status, body = call(
        "PATCH",
        f"{_BASE}/{workspace_id}",
        branch_id,
        body={"expected_revision": current["revision"], "patch": noop},
    )
    assert status == 200, body
    assert body["revision"] == current["revision"]
    assert body["changed_files"] == {}
    assert body["deleted_paths"] == []
    assert body["unchanged"] is True
    assert "changed nothing" in body["note"]


def _rest_call(client: TestClient) -> Any:
    def call(method: str, path: str, branch_id: str | None, body=None, query=None):
        headers = {"X-Lodge-Branch-Id": branch_id} if branch_id else {}
        response = client.request(method, path, headers=headers, json=body, params=query)
        return response.status_code, response.json()

    return call


def test_rest_branch_patch_reads_back_on_the_branch_and_leaves_main(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "name": "Readback", "source_files": _FILES},
    )
    assert created.status_code == 201, created.text
    workspace_id = created.json()["id"]
    branch = _branch(db_session, project)

    call = _rest_call(admin_client)
    _assert_branch_readback(call, workspace_id, str(branch.id), main_files=_FILES)
    _assert_noop_patch_says_so(call, workspace_id, str(branch.id))
    _assert_noop_patch_says_so(call, workspace_id, None)

    listed = admin_client.get(
        _BASE,
        params={"project_id": str(project.id)},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 1
    assert listed.json()[0]["revision"] == 3


def test_noop_patch_on_a_branch_does_not_fork_the_app(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "name": "Noop", "source_files": _FILES},
    )
    assert created.status_code == 201, created.text
    workspace_id = created.json()["id"]
    branch = _branch(db_session, project)

    call = _rest_call(admin_client)
    _assert_noop_patch_says_so(call, workspace_id, str(branch.id))

    changes = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert changes == []


def _rpc(client: TestClient, token: str, name: str, arguments: dict[str, Any]) -> Any:
    response = client.post(
        "/api/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


_MCP_TOOLS = {
    ("PATCH", ""): "update_app_workspace",
    ("GET", ""): "get_app_workspace",
    ("GET", "/files"): "get_app_workspace_file",
}


def test_mcp_branch_patch_reads_back_on_the_branch_and_leaves_main(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    person = make_user(db_session)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, ["read:apps", "write:apps"], [project.id])
    created = _rpc(
        client,
        key,
        "create_app_workspace",
        {"body": {"project_id": str(project.id), "name": "Readback", "source_files": _FILES}},
    )
    assert not created["isError"], created
    workspace_id = json.loads(created["content"][0]["text"])["id"]
    branch = _branch(db_session, project)

    def call(method: str, path: str, branch_id: str | None, body=None, query=None):
        suffix = path.removeprefix(f"{_BASE}/{workspace_id}")
        arguments: dict[str, Any] = {"workspace_id": workspace_id, **(query or {})}
        if body is not None:
            arguments["body"] = body
        if branch_id:
            arguments["lodge_branch_id"] = branch_id
        result = _rpc(client, key, _MCP_TOOLS[(method, suffix)], arguments)
        text = result["content"][0]["text"]
        if result["isError"]:
            return int(text.split()[1]), text
        return 200, json.loads(text)

    _assert_branch_readback(call, workspace_id, str(branch.id), main_files=_FILES)
    _assert_noop_patch_says_so(call, workspace_id, str(branch.id))
