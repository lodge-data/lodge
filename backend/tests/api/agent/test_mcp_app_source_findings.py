"""An MCP client that writes off-theme app source is told so in the tool result."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.agent.platform_guide.render import app_styling_markdown
from backend.modules.app_workspaces.ide_filesystem import canonical_package_json
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,
)
from backend.tests.api.agent.test_mcp_endpoint import _rpc

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]

_GRADIENT_CSS = ".board {\n  background: linear-gradient(#0b1220, #111827);\n}\n"
_FILES = {
    "package.json": canonical_package_json(None, {"react": "19.2.5", "react-dom": "19.2.5"}),
    "src/main.tsx": "import './styles.css';\nimport App from './App';\n\nexport default App;\n",
    "src/App.tsx": (
        'export default function App() {\n  return <main className="board">Goals</main>;\n}\n'
    ),
    "src/styles.css": ".board {\n  background: var(--card);\n}\n",
}


def _payload(client: TestClient, key: str, name: str, arguments: dict) -> dict:
    result = _rpc(client, key, "tools/call", {"name": name, "arguments": arguments}).json()
    assert not result["result"]["isError"], result
    return json.loads(result["result"]["content"][0]["text"])


def test_an_mcp_app_write_with_its_own_palette_returns_lodge_theme_findings(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session, is_admin=True)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, ["read:apps", "write:apps"], [project.id])
    created = _payload(
        client,
        key,
        "create_app_workspace",
        {"body": {"project_id": str(project.id), "name": "Scoreboard", "source_files": _FILES}},
    )
    assert created["source_findings"] == []

    updated = _payload(
        client,
        key,
        "update_app_workspace",
        {
            "workspace_id": created["id"],
            "body": {
                "expected_revision": created["revision"],
                "files_upsert": {"src/styles.css": _GRADIENT_CSS},
            },
        },
    )

    kinds = {finding["kind"] for finding in updated["source_findings"]}
    assert {"custom_gradient", "fixed_palette_color"} <= kinds
    assert "Lodge theme variables" in updated["source_findings_guidance"]


def test_every_app_source_write_carries_the_app_rules_and_reads_do_not(
    client: TestClient, db_session: Session
) -> None:
    from backend.api.mcp.guidance import APP_SOURCE_WRITES
    from backend.api.public_contract import public_operations

    published = {(op["method"].upper(), op["path"]) for op in public_operations()}
    assert APP_SOURCE_WRITES <= published

    person = make_user(db_session, is_admin=True)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, ["read:apps", "write:apps"], [project.id])

    tools = {
        tool["name"]: tool["description"]
        for tool in _rpc(client, key, "tools/list").json()["result"]["tools"]
    }
    for name in ("create_app_workspace", "update_app_workspace"):
        assert "Use Lodge theme tokens and semantic Tailwind utilities" in tools[name]
        assert "Review source_findings after saving" in tools[name]
    assert "Review source_findings after saving" not in tools["get_app_workspace"]

    def call(name: str, arguments: dict) -> dict:
        return _rpc(client, key, "tools/call", {"name": name, "arguments": arguments}).json()[
            "result"
        ]

    created = call(
        "create_app_workspace",
        {"body": {"project_id": str(project.id), "name": "Outreach", "source_files": _FILES}},
    )
    assert not created["isError"]
    assert "## Building an app" in created["content"][1]["text"]
    assert app_styling_markdown() in created["content"][1]["text"]
    assert "lucide-react (declared in package.json)" in created["content"][1]["text"]
    workspace = json.loads(created["content"][0]["text"])

    updated = call(
        "update_app_workspace",
        {
            "workspace_id": workspace["id"],
            "body": {
                "expected_revision": workspace["revision"],
                "files_upsert": {
                    "src/App.tsx": (
                        "import {\n  Mail,\n} from 'lucide-react';\n"
                        'export default () => <main className="board"><Mail /></main>;\n'
                    )
                },
            },
        },
    )
    assert not updated["isError"]
    assert "## Building an app" in updated["content"][1]["text"]
    assert app_styling_markdown() in updated["content"][1]["text"]
    payload = json.loads(updated["content"][0]["text"])
    undeclared = [f for f in payload["source_findings"] if f["kind"] == "dependency_undeclared"]
    assert [(f["path"], "'lucide-react'" in f["message"]) for f in undeclared] == [
        ("src/App.tsx", True)
    ]
    assert "undeclared dependencies must be fixed" in payload["source_findings_guidance"]

    read = call("get_app_workspace", {"workspace_id": workspace["id"]})
    assert len(read["content"]) == 1

    conflict = call(
        "update_app_workspace",
        {
            "workspace_id": workspace["id"],
            "body": {"expected_revision": workspace["revision"], "name": "Stale"},
        },
    )
    assert conflict["isError"] and len(conflict["content"]) == 1
