from __future__ import annotations

import asyncio
import json

import pytest

from backend.core.agent.app_workspace import (
    ControlAppWorkspaceTool,
    QueryAppWorkspaceTool,
    diagnostics,
    preview_run,
)
from backend.core.agent.app_workspace.building_guide import building_guide
from backend.core.agent.app_workspace.sdk_reference import find_in_sdk_reference
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.loop.messages import build_tool_history_content, split_tool_result_payload
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.registry import ToolRegistry
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.app_contracts import (
    MAX_DEPENDENCIES,
    MAX_SOURCE_FILE_BYTES,
    MAX_SOURCE_FILES,
    validate_dependencies,
    validate_source_directories,
    validate_source_files,
)
from backend.modules.app_workspaces.runtime_diagnostics import normalize_report
from backend.modules.app_workspaces.service import (
    DEFAULT_SOURCE_FILES,
    create_app_workspace,
)
from backend.modules.app_workspaces.starter_source import starter_source
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user


@pytest.mark.parametrize(
    "source_files",
    [
        {},
        {"/src/main.tsx": "x"},
        {"src/../main.tsx": "x"},
        {"src\\main.tsx": "x"},
        {"src/main.tsx": "x", "src/components": "x", "src/components/Button.tsx": "x"},
        {"src/main.tsx": "x", "src/big.ts": "x" * (MAX_SOURCE_FILE_BYTES + 1)},
        {
            "src/main.tsx": "x",
            **{f"src/{index}.ts": "x" for index in range(MAX_SOURCE_FILES)},
        },
    ],
)
def test_source_contract_rejects_unsafe_or_unbounded_maps(
    source_files: dict[str, str],
) -> None:
    with pytest.raises(ValueError):
        validate_source_files(source_files)


@pytest.mark.parametrize(
    "dependencies",
    [
        {"../react": "19.0.0"},
        {"react": "https://example.test/react.tgz"},
        {"react": "git+ssh://example.test/react"},
        {"react": "19.0.0#fragment"},
        {"react": "^19.2.0"},
        {"react": ">=19 <20"},
        {"react": "latest"},
        {"react": "19.2.5-01"},
        {f"package-{index}": "latest" for index in range(MAX_DEPENDENCIES + 1)},
    ],
)
def test_dependency_contract_rejects_unsafe_or_unbounded_specs(
    dependencies: dict[str, str],
) -> None:
    with pytest.raises(ValueError):
        validate_dependencies(dependencies)


def test_dependency_contract_accepts_exact_semver_with_prerelease_and_build() -> None:
    dependencies = {
        "react": "19.2.5",
        "@tanstack/react-query": "5.90.2-beta.1",
        "date-fns": "4.1.0+build.7",
    }
    assert validate_dependencies(dependencies) == dependencies


def test_directory_contract_preserves_empty_paths_and_rejects_file_collisions() -> None:
    files = {"src/main.tsx": "main", "public/config": "file"}
    assert validate_source_directories(["src/empty", "src", "src/empty"], files) == [
        "src",
        "src/empty",
    ]
    with pytest.raises(ValueError, match="both a file and a directory"):
        validate_source_directories(["public/config/child"], files)


def test_agent_tool_contract_exposes_file_edits_and_paginated_reads() -> None:
    query = QueryAppWorkspaceTool.__new__(QueryAppWorkspaceTool)
    control = ControlAppWorkspaceTool.__new__(ControlAppWorkspaceTool)

    query_schema = query.schema()["parameters"]
    control_schema = control.schema()["parameters"]
    assert set(query_schema["properties"]["action"]["enum"]) == {
        "list_workspaces",
        "read_workspace",
        "read_file",
        "list_tree",
        "grep",
        "list_versions",
        "read_building_guide",
        "read_sdk_reference",
        "read_diagnostics",
        "wait_for_diagnostics",
    }
    assert set(control_schema["properties"]["action"]["enum"]) == {
        "apply_patch",
        "run_preview",
        "update_files",
        "replace_dependencies",
        "rename",
    }
    assert "expected_revision" in control_schema["properties"]
    assert "directories_upsert" in control_schema["properties"]
    assert query.paged_collections() == {
        "rows": PageSpec(path="rows", carry_params=("action",)),
        "entries": PageSpec(path="entries", carry_params=("action", "workspace_id")),
        "matches": PageSpec(
            path="matches",
            carry_params=(
                "action",
                "workspace_id",
                "pattern",
                "path_pattern",
                "case_sensitive",
            ),
        ),
        "versions": PageSpec(
            path="versions",
            carry_params=("action", "workspace_id"),
        ),
        "files": PageSpec(path="files", carry_params=("action", "workspace_id")),
        "directories": PageSpec(path="directories", carry_params=("action", "workspace_id")),
    }
    assert query.history_token_budget() == 10_000
    ToolRegistry().register_query(query)
    preview = control.preview({"action": "run_preview"})
    assert preview is not None and preview.reversible is False


@pytest.mark.integration
@pytest.mark.usefixtures("acting_admin")
def test_control_tool_requests_an_approved_current_revision_preview_run(
    db_session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="Runnable app",
    )
    db_session.commit()
    tool = ControlAppWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=None,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="app-run-call",
            turn_index=0,
            user_id=admin_user.id,
        )
    )

    result = asyncio.run(
        tool.execute({"action": "run_preview", "expected_revision": workspace.revision})
    )

    assert "error" not in result
    assert result["command"] == {
        "action": "run_preview",
        "open_workspace": "app",
        "workspace_id": str(workspace.id),
        "workspace_name": workspace.name,
        "workspace_revision": workspace.revision,
        "view": "preview",
        "run": True,
        "steps": [],
    }
    assert "wait_for_diagnostics" in result["_llm_summary"]

    stale = asyncio.run(tool.execute({"action": "run_preview", "expected_revision": 99}))
    assert "revision conflict" in stale["error"]


@pytest.mark.integration
@pytest.mark.usefixtures("acting_admin")
def test_an_edit_can_run_the_app_and_answer_with_what_it_showed(
    db_session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="Seen app",
    )
    db_session.commit()
    tool = ControlAppWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=None,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="app-run-call",
            turn_index=0,
            user_id=admin_user.id,
        )
    )
    edit = {
        "action": "update_files",
        "guide_key": building_guide()["guide_key"],
        "files_upsert": {"src/Feature.tsx": "export default () => <p>Live</p>;"},
        "steps": [{"do": "click", "on": "Lot 1"}],
        "run_after": True,
    }
    preview = tool.preview(edit)
    assert preview is not None and preview.reversible is False

    # The queue is Redis, which has its own tests; here it is one slot.
    queue: dict = {}

    def ask(workspace_id, revision, *, requested_by, steps=None):
        queue.update(revision=revision, claimed_at=None, steps=steps)
        return True

    reports: dict = {}
    monkeypatch.setattr(preview_run, "record_preview_request", ask)
    monkeypatch.setattr(preview_run, "read_preview_request", lambda _id: queue or None)
    monkeypatch.setattr(diagnostics, "read_preview_request", lambda _id: queue or None)
    monkeypatch.setattr(preview_run, "clear_report", lambda _id: reports.clear())
    monkeypatch.setattr(diagnostics, "read_report", lambda _id: reports or None)

    # Nobody has it open: the chat gets the command that opens it.
    monkeypatch.setattr(preview_run, "OPEN_APP_GRACE_SECONDS", 0.0)
    unopened = asyncio.run(tool.execute({**edit, "expected_revision": 1}))
    assert unopened["command"]["action"] == "run_preview"
    assert unopened["command"]["workspace_revision"] == 2
    assert "Revision is now 2" in unopened["_llm_summary"]
    assert "wait_for_diagnostics" in unopened["_llm_summary"]

    asked: list[dict] = []

    def open_page(workspace_id, *, revision, **_wait):
        """A page with the app open: it takes the run and reports."""
        asked.append(dict(queue))
        queue.clear()
        reports.update(
            normalize_report(
                {"build_status": "ready", "rendered": {"body_text_sample": "Lot 1 gained"}},
                revision=revision,
            )
        )
        return reports

    monkeypatch.setattr(preview_run, "wait_for_report", open_page)
    seen = asyncio.run(
        tool.execute(
            {
                **edit,
                "expected_revision": 2,
                "files_upsert": {"src/Feature.tsx": "export default () => <p>New</p>;"},
            }
        )
    )
    assert "error" not in seen, seen
    assert asked[0]["steps"] == [{"do": "click", "on": "Lot 1"}]
    assert "Revision is now 3" in seen["_llm_summary"]
    assert "Lot 1 gained" in seen["_llm_summary"]
    # It has run, so the page is told to reload and never to run it again.
    assert (seen["command"]["action"], seen["command"]["run"]) == ("update_files", False)

    # Leaving the revision out runs the saved one.
    again = asyncio.run(tool.execute({"action": "run_preview"}))
    assert again["runtime"]["reported_revision"] == 3
    assert "command" not in again and "_llm_summary" not in again

    refused = asyncio.run(
        tool.execute({**edit, "expected_revision": 3, "steps": [{"do": "hover", "on": "x"}]})
    )
    assert "step 1" in refused["error"]
    db_session.refresh(workspace)
    assert workspace.revision == 3


def test_the_sdk_reference_answers_a_lookup_by_name() -> None:
    found = find_in_sdk_reference("lodgeDerivedRef valueRef")
    assert {"lodgeDerivedRef", "valueRef"} <= {m["name"] for m in found["methods"]}
    assert len(found["methods"]) < 6
    missing = find_in_sdk_reference("teleport")
    assert missing["methods"] == [] and "lodgeRef" in missing["method_names"]


@pytest.mark.integration
@pytest.mark.usefixtures("acting_admin")
def test_control_tool_executes_file_edits_and_rejects_invalid_or_stale_updates(
    db_session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="Agent app",
    )
    db_session.commit()
    tool = ControlAppWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=None,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="app-call",
            turn_index=0,
            user_id=admin_user.id,
        )
    )

    updated = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 1,
                "files_upsert": {"src/Feature.tsx": "export default () => <p>Live</p>;"},
                "directories_upsert": ["public/generated/icons"],
                "delete_paths": ["src/styles.css"],
            }
        )
    )
    assert "error" not in updated
    assert updated["workspace"]["revision"] == 2
    assert {item["path"] for item in updated["workspace"]["files"]} == {
        *(path for path in DEFAULT_SOURCE_FILES if path != "src/styles.css"),
        "src/Feature.tsx",
    }
    assert updated["command"]["reload"] is True
    assert "public/generated/icons" in updated["workspace"]["directories"]

    patched = asyncio.run(
        tool.execute(
            {
                "action": "apply_patch",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 2,
                "patch": """*** Begin Patch
*** Update File: src/Feature.tsx
@@
-export default () => <p>Live</p>;
+export default () => <p>Patched</p>;
*** Add File: src/ranking.ts
+export const ranking = 'operational';
*** Update File: package.json
@@
   "dependencies": {
+    "date-fns": "4.1.0",
     "lucide-react": "0.468.0",
*** End Patch""",
            }
        )
    )
    # The diff is display data. It must reach the browser and it must not
    # reach the model: the agent wrote this patch, and re-reading its own
    # hunks on every later turn is the single most expensive thing that could
    # sit in tool history.
    ui_result, llm_override = split_tool_result_payload(patched)
    assert "changes" in ui_result
    assert ui_result["changes"]["added"] >= 1
    assert any(
        item["path"] == "src/ranking.ts" and item["status"] == "added"
        for item in ui_result["changes"]["files"]
    )
    assert "_llm_summary" not in ui_result
    assert llm_override is not None
    assert "insertions(+)" in llm_override
    assert "revision is now 3" in llm_override.lower()
    assert "export const ranking" not in llm_override, "the body must stay out of history"

    assert "error" not in patched
    assert patched["workspace"]["revision"] == 3
    assert {item["path"] for item in patched["workspace"]["files"]} >= {
        "src/Feature.tsx",
        "src/ranking.ts",
    }
    assert patched["workspace"]["dependencies"]["date-fns"] == "4.1.0"

    removed = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 3,
                "files_upsert": {"public/generated/output.txt": "complete"},
                "delete_paths": ["public/generated"],
            }
        )
    )
    assert "error" not in removed
    assert removed["workspace"]["revision"] == 4
    assert any(
        item["path"] == "public/generated/output.txt" for item in removed["workspace"]["files"]
    )
    assert not any(
        path.startswith("public/generated") for path in removed["workspace"]["directories"]
    )

    malformed_delete = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 4,
                "delete_paths": ["../escape"],
            }
        )
    )
    assert "source path" in malformed_delete["error"]

    stale = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 2,
                "files_upsert": {"src/App.tsx": "stale"},
            }
        )
    )
    assert "revision conflict" in stale["error"]

    invalid = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 3,
                "files_upsert": {"../escape.tsx": "bad"},
            }
        )
    )
    assert "source path" in invalid["error"] or "invalid source path" in invalid["error"]

    oversized = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 3,
                "files_upsert": {"src/huge.tsx": "x" * (MAX_SOURCE_FILE_BYTES + 1)},
            }
        )
    )
    assert "byte limit" in oversized["error"]

    empty = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 3,
                "files_upsert": {},
                "delete_paths": [],
            }
        )
    )
    assert "requires files_upsert" in empty["error"]

    no_op = asyncio.run(
        tool.execute(
            {
                "action": "update_files",
                "guide_key": building_guide()["guide_key"],
                "expected_revision": 4,
                "files_upsert": {"src/App.tsx": starter_source("Agent app")["src/App.tsx"]},
            }
        )
    )
    assert "error" not in no_op
    assert no_op["workspace"]["revision"] == 4

    blank_name = asyncio.run(tool.execute({"action": "rename", "name": "   "}))
    assert "name must contain" in blank_name["error"]


@pytest.mark.integration
def test_query_tool_lists_bounded_workspace_summaries(
    db_session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    for name in ("First app", "Second app"):
        create_app_workspace(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            name=name,
        )
    db_session.commit()
    tool = QueryAppWorkspaceTool(
        session_factory,
        project.id,
        auth_user=auth_user(admin_user),
    )

    first_page = asyncio.run(tool.execute({"action": "list_workspaces", "offset": 0, "limit": 1}))
    assert first_page["row_count"] == 1
    assert first_page["has_more"] is True
    assert first_page["next_offset"] == 1
    assert "files" not in first_page["rows"][0]
    assert "dependencies" not in first_page["rows"][0]

    second_page = asyncio.run(tool.execute({"action": "list_workspaces", "offset": 1, "limit": 1}))
    assert second_page["row_count"] == 1
    assert second_page["has_more"] is False


@pytest.mark.integration
def test_query_tool_reads_source_in_lossless_model_sized_chunks(
    db_session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    source = "const value = 'read-once';\n" * 1_000
    source_files = {**DEFAULT_SOURCE_FILES, "src/App.tsx": source}
    workspace = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        name="Chunked app",
        source_files=source_files,
    )
    db_session.commit()
    tool = QueryAppWorkspaceTool(
        session_factory,
        project.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )

    first = asyncio.run(tool.execute({"action": "read_file", "path": "src/App.tsx"}))
    second = asyncio.run(
        tool.execute(
            {
                "action": "read_file",
                "path": "src/App.tsx",
                "offset": first["next_offset"],
            }
        )
    )

    assert first["complete"] is False
    assert second["complete"] is True
    assert first["content"] + second["content"] == source

    history, report = build_tool_history_content(
        first,
        json.dumps(first),
        is_error=False,
        llm_override=None,
        tool_name=tool.name(),
        tool_input={"action": "read_file", "path": "src/App.tsx"},
        paged=tool.paged_collections(),
        tool_budget_tokens=tool.history_token_budget(),
    )
    assert json.loads(history)["content"] == first["content"]
    assert report == {}
