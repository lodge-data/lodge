"""The app a new workspace opens with, and what the agent is told about it."""

from __future__ import annotations

import asyncio
import re
import uuid

import pytest

from backend.core.agent.app_workspace.building_rules import STARTER_APP_RULE
from backend.core.agent.workspace_tabs.tools import OpenWorkspaceTabTool
from backend.models.communications.conversations import Conversation
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import update_app_workspace
from backend.modules.app_workspaces.starter_source import STARTER_DEPENDENCIES, starter_source
from backend.modules.app_workspaces.static_analysis import analyze_sources
from backend.modules.public_apps.read_types import types_read

EVERY_TYPE_FILES = (
    "src/components/RecordDialog.tsx",
    "src/components/RecordList.tsx",
    "src/lib/everyType.ts",
)
FINISHED_APP = """import { DataTable, useLoad } from './components/ui';
import { nameOf } from './lib/format';
import { loadLinks, loadRecords } from './lib/records';

export default function App() {
  const orders = useLoad('orders', async () => {
    const [rows, links] = await Promise.all([
      loadRecords('order', ['total']),
      loadLinks('order_customer'),
    ]);
    return rows.filter((row) => links.some((link) => link.from_entity_id === row.id));
  });
  const columns = [{ key: 'name', label: 'Order', render: nameOf }];
  return <DataTable rows={orders.data ?? []} columns={columns} />;
}
"""


def _public_types(files: dict[str, str]) -> tuple[str, ...] | None:
    return types_read(
        files,
        project_types=["order", "customer", "salary"],
        links={"order_customer": ["order", "customer"]},
    ).types


def test_a_finished_app_gives_out_only_the_types_it_names() -> None:
    # Unchanged, its screens list everything the project holds.
    assert _public_types(starter_source("Orders")) is None
    files = {**starter_source("Orders"), "src/App.tsx": FINISHED_APP}
    for path in EVERY_TYPE_FILES:
        assert path in STARTER_APP_RULE
        del files[path]
    assert _public_types(files) == ("customer", "order")
    assert analyze_sources(files, STARTER_DEPENDENCIES) == []


def test_the_starter_passes_the_checks_every_app_is_held_to() -> None:
    assert analyze_sources(starter_source("Orders"), STARTER_DEPENDENCIES) == []


def test_the_starter_is_titled_with_the_app_name_as_written() -> None:
    source = starter_source('Ana\'s "big" list')["src/App.tsx"]
    assert 'const TITLE = "Ana\'s \\"big\\" list";' in source
    assert "const TITLE = 'App';" in starter_source()["src/App.tsx"]


@pytest.mark.parametrize("module", ["./lib/records", "./lib/format", "./components/ui"])
def test_every_piece_the_rule_names_is_exported(module: str) -> None:
    files = starter_source()
    path = next(path for path in files if path.startswith(f"src/{module[2:]}."))
    exported = set(
        re.findall(r"^export (?:async )?(?:function|const|type) (\w+)", files[path], re.M)
    )
    described = STARTER_APP_RULE.split(f"{module}: ")[1].split(". ")[0]
    called = {name for name in re.findall(r"\b(\w+)\(", described) if name != "render"}
    assert called and called <= exported


@pytest.mark.integration
def test_opening_a_new_app_says_what_it_holds_until_it_is_edited(
    db_session, session_factory, project, admin_user
) -> None:
    conversation = Conversation(
        id=uuid.uuid4(), project_id=project.id, user_id=admin_user.id, title="Build"
    )
    db_session.add(conversation)
    db_session.commit()
    tool = OpenWorkspaceTabTool(session_factory, conversation.id, admin_user.id, project.id)

    opened = asyncio.run(tool.execute({"workspace_kind": "app", "label": "Orders"}))

    start = opened["starting_point"]
    assert start["revision"] == 1
    assert "src/components/ui.tsx" in start["files"]
    assert start["use"] == STARTER_APP_RULE

    app = db_session.get(AppWorkspace, uuid.UUID(opened["opened_tab"]["workspace_id"]))
    update_app_workspace(
        db_session,
        workspace=app,
        actor_id=admin_user.id,
        expected_revision=1,
        source_files={**app.source_files, "src/styles.css": ".mine {}\n"},
    )
    db_session.commit()
    again = asyncio.run(
        tool.execute({"workspace_kind": "app", "workspace_id": str(app.id), "label": "Orders"})
    )
    assert "starting_point" not in again
