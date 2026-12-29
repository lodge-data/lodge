"""Changed-files-only updates, explicit replace and single-file reads of app workspaces."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.agent.app_workspace.building_guide import building_guide
from backend.core.agent.app_workspace.control_tool import ControlAppWorkspaceTool
from backend.models.access.users import User
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.ide_filesystem import canonical_package_json
from backend.modules.app_workspaces.service import create_app_workspace
from backend.modules.permissions import add_member
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.support.acting_person import acting_as

pytestmark = pytest.mark.integration

_BASE = "/api/app-workspaces"
_LINES = "".join(f"export const v{i} = {i};\n" for i in range(2_000))
_FILES = {
    # Already in the canonical form every changed-files update rewrites it to.
    "package.json": canonical_package_json(None, {"react": "19.2.5", "react-dom": "19.2.5"}),
    "src/main.tsx": "import './App';\n",
    "src/App.tsx": "export default () => <main>one</main>;\n",
    "src/util.ts": "export const util = 1;\n",
    "src/big.ts": _LINES,
    "src/other.ts": _LINES.replace("v", "w"),
    "src/styles.css": "body { margin: 0; }\n",
}


def _app(
    db_session: Session,
    project: Project,
    user: User | None = None,
    *,
    source_files: dict[str, str] | None = None,
) -> AppWorkspace:
    row = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=user.id if user else None,
        name="Partial",
        source_files=dict(_FILES if source_files is None else source_files),
        source_directories=["src"],
    )
    db_session.commit()
    return row


def _get(client: TestClient, workspace_id: uuid.UUID) -> dict:
    response = client.get(f"{_BASE}/{workspace_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _patch_text(path: str, old: str, new: str) -> str:
    return f"*** Begin Patch\n*** Update File: {path}\n@@\n-{old}\n+{new}\n*** End Patch"


def _patch(client: TestClient, app: AppWorkspace, revision: int | None = 1, **body: object):
    payload = dict(body)
    if revision is not None:
        payload["expected_revision"] = revision
    return client.patch(f"{_BASE}/{app.id}", json=payload)


def test_patch_one_line_in_each_of_n_files_leaves_every_other_byte_identical(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    patch = (
        "*** Begin Patch\n"
        "*** Update File: src/big.ts\n@@\n-export const v777 = 777;\n+export const v777 = 'x';\n"
        "*** Update File: src/other.ts\n@@\n-export const w5 = 5;\n+export const w5 = 'y';\n"
        "*** End Patch"
    )
    response = _patch(admin_client, app, patch=patch)
    assert response.status_code == 200, response.text
    body = response.json()
    files = body["source_files"]
    assert files["src/big.ts"] == _FILES["src/big.ts"].replace("v777 = 777;", "v777 = 'x';")
    assert files["src/other.ts"] == _FILES["src/other.ts"].replace("w5 = 5;", "w5 = 'y';")
    untouched = {k: v for k, v in files.items() if k not in {"src/big.ts", "src/other.ts"}}
    assert untouched == {k: v for k, v in _FILES.items() if k not in {"src/big.ts", "src/other.ts"}}
    assert body["revision"] == 2
    assert body["changed_files"] == {
        "src/big.ts": len(files["src/big.ts"].encode()),
        "src/other.ts": len(files["src/other.ts"].encode()),
    }
    assert body["deleted_paths"] == []


def test_bad_patch_is_rejected_and_writes_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    patch = (
        "*** Begin Patch\n"
        "*** Update File: src/big.ts\n@@\n-export const v1 = 1;\n+export const v1 = 'x';\n"
        "*** Update File: src/other.ts\n@@\n-no such line\n+x\n"
        "*** End Patch"
    )
    for body in ({"patch": patch}, {"patch": "not a patch"}, {"patch": ""}):
        response = _patch(admin_client, app, **body)
        assert response.status_code == 422, response.text
    current = _get(admin_client, app.id)
    assert current["revision"] == 1
    assert current["source_files"] == _FILES


def test_script_syntax_error_leaves_the_working_revision_intact(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    invalid = _patch(
        admin_client,
        app,
        patch=_patch_text(
            "src/util.ts", "export const util = 1;", "export const util = [{ { id: 1 }];"
        ),
        files_upsert={"src/new.ts": "export const valid = true;\n"},
    )
    assert invalid.status_code == 422, invalid.text
    assert "src/util.ts:1:" in invalid.json()["detail"]
    assert "Expected identifier" in invalid.json()["detail"]
    current = _get(admin_client, app.id)
    assert current["revision"] == 1
    assert current["source_files"] == _FILES

    valid = _patch(
        admin_client, app, files_upsert={"src/util.ts": "export const util = [{ id: 1 }];\n"}
    )
    assert valid.status_code == 200, valid.text
    assert valid.json()["revision"] == 2


def test_patch_can_update_another_file_or_repair_a_legacy_syntax_error(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project, source_files={**_FILES, "src/util.ts": "export const util = {"})

    unrelated = _patch(admin_client, app, files_upsert={"src/new.ts": "export {};\n"})
    assert unrelated.status_code == 200, unrelated.text
    assert _get(admin_client, app.id)["source_files"]["src/util.ts"] == "export const util = {"

    repaired = _patch(admin_client, app, revision=2, files_upsert={"src/util.ts": "export {};\n"})
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["revision"] == 3


def test_stale_revision_is_409_with_current_revision_even_for_a_patch_that_no_longer_applies(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    first = _patch(
        admin_client,
        app,
        patch=_patch_text("src/util.ts", "export const util = 1;", "export const util = 2;"),
    )
    assert first.status_code == 200, first.text
    stale = _patch(
        admin_client,
        app,
        patch=_patch_text("src/util.ts", "export const util = 1;", "export const util = 3;"),
    )
    assert stale.status_code == 409, stale.text
    assert "current 2" in stale.json()["detail"]
    assert _get(admin_client, app.id)["source_files"]["src/util.ts"] == "export const util = 2;\n"


def test_files_upsert_directories_and_delete_paths(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    response = _patch(
        admin_client,
        app,
        files_upsert={"src/new.ts": "export {};\n", "src/App.tsx": "two\n"},
        directories_upsert=["public/icons"],
        delete_paths=["src/styles.css"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    files = body["source_files"]
    assert "src/styles.css" not in files
    assert files["src/new.ts"] == "export {};\n"
    assert files["src/App.tsx"] == "two\n"
    assert files["src/util.ts"] == _FILES["src/util.ts"]
    assert "public/icons" in body["source_directories"]
    assert set(body["changed_files"]) == {"src/new.ts", "src/App.tsx"}
    assert body["deleted_paths"] == ["src/styles.css"]


def test_delete_and_upsert_validation_names_the_offending_path(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    missing = _patch(admin_client, app, delete_paths=["src/ghost.ts"])
    assert missing.status_code == 422 and "src/ghost.ts" in missing.text
    both = _patch(
        admin_client, app, files_upsert={"src/util.ts": "x\n"}, delete_paths=["src/util.ts"]
    )
    assert both.status_code == 422 and "src/util.ts" in both.text
    entry = _patch(admin_client, app, delete_paths=["src/main.tsx"])
    assert entry.status_code == 422
    unsafe = _patch(admin_client, app, files_upsert={"../escape.ts": "x\n"})
    assert unsafe.status_code == 422
    oversized = _patch(admin_client, app, files_upsert={"src/huge.ts": "x" * (1024 * 1024 + 1)})
    assert oversized.status_code == 422
    nothing = _patch(admin_client, app, files_upsert={})
    assert nothing.status_code == 422
    assert _get(admin_client, app.id)["source_files"] == _FILES


def test_changed_files_update_requires_expected_revision(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    response = _patch(admin_client, app, revision=None, delete_paths=["src/util.ts"])
    assert response.status_code == 422, response.text
    assert _get(admin_client, app.id)["source_files"] == _FILES


def _git_diff(path: str, old: str, new: str) -> str:
    return (
        f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n"
        f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-{old}\n+{new}\n"
    )


def test_unified_diff_patch_edits_one_line_and_leaves_every_other_byte_identical(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    patch = (
        "--- a/src/big.ts\n+++ b/src/big.ts\n@@ -1000,3 +1000,3 @@\n"
        " export const v999 = 999;\n-export const v1000 = 1000;\n"
        "+export const v1000 = 'x';\n export const v1001 = 1001;\n"
    )

    response = _patch(admin_client, app, patch=patch)

    assert response.status_code == 200, response.text
    body = response.json()
    files = body["source_files"]
    assert files["src/big.ts"] == _FILES["src/big.ts"].replace("v1000 = 1000;", "v1000 = 'x';")
    assert {k: v for k, v in files.items() if k != "src/big.ts"} == {
        k: v for k, v in _FILES.items() if k != "src/big.ts"
    }
    assert set(body["changed_files"]) == {"src/big.ts"}


def test_unified_diff_patch_adds_and_deletes_files(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    patch = (
        "--- /dev/null\n+++ b/src/added.ts\n@@ -0,0 +1,2 @@\n+export const a = 1;\n"
        "+export const b = 2;\n"
        "--- a/src/styles.css\n+++ /dev/null\n@@ -1 +0,0 @@\n-body { margin: 0; }\n"
    )

    response = _patch(admin_client, app, patch=patch)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source_files"]["src/added.ts"] == "export const a = 1;\nexport const b = 2;\n"
    assert "src/styles.css" not in body["source_files"]
    assert body["deleted_paths"] == ["src/styles.css"]


def test_malformed_unified_diff_is_422_with_an_actionable_detail(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    stale = _git_diff("src/util.ts", "export const util = 7;", "export const util = 8;")

    response = _patch(admin_client, app, patch=stale)

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "src/util.ts" in detail
    assert "'export const util = 7;'" in detail
    assert "--- a/src/App.tsx\n+++ b/src/App.tsx" in detail
    assert "*** Begin Patch" in detail
    assert "Never resend unchanged files" in detail
    assert _get(admin_client, app.id)["source_files"] == _FILES


def test_single_file_read(admin_client: TestClient, db_session: Session, project: Project) -> None:
    app = _app(db_session, project)
    found = admin_client.get(f"{_BASE}/{app.id}/files", params={"path": "src/util.ts"})
    assert found.status_code == 200, found.text
    assert found.json() == {
        "workspace_id": str(app.id),
        "revision": 1,
        "path": "src/util.ts",
        "content": _FILES["src/util.ts"],
    }
    assert (
        admin_client.get(f"{_BASE}/{app.id}/files", params={"path": "src/none.ts"}).status_code
        == 404
    )
    assert admin_client.get(f"{_BASE}/{app.id}/files", params={"path": "../x"}).status_code == 422
    unknown = admin_client.get(f"{_BASE}/{uuid.uuid4()}/files", params={"path": "src/util.ts"})
    assert unknown.status_code == 404


def test_single_file_read_is_gated_like_the_full_read(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    other = Project(tenant_id=project.tenant_id, name="Other", owner_id=project.owner_id)
    db_session.add(other)
    db_session.flush()
    secret = _app(db_session, other)
    mine = _app(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    ok = user_client.get(f"{_BASE}/{mine.id}/files", params={"path": "src/util.ts"})
    assert ok.status_code == 200
    denied = user_client.get(f"{_BASE}/{secret.id}/files", params={"path": "src/util.ts"})
    assert denied.status_code == user_client.get(f"{_BASE}/{secret.id}").status_code
    assert denied.status_code in {403, 404}
    viewer_write = _patch(user_client, mine, delete_paths=["src/util.ts"])
    assert viewer_write.status_code in {403, 404}


def test_changed_files_update_on_a_branch_forks_and_leaves_main_untouched(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"partial-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    headers = {"X-Lodge-Branch-Id": str(branch.id)}

    first = admin_client.patch(
        f"{_BASE}/{app.id}",
        headers=headers,
        json={
            "expected_revision": 1,
            "files_upsert": {"src/App.tsx": "export default 'branch one';\n"},
            "delete_paths": ["src/styles.css"],
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["revision"] == 2
    second = admin_client.patch(
        f"{_BASE}/{app.id}",
        headers=headers,
        json={
            "expected_revision": 2,
            "patch": _patch_text("src/util.ts", "export const util = 1;", "export const util = 9;"),
        },
    )
    assert second.status_code == 200, second.text
    files = second.json()["source_files"]
    assert files["src/App.tsx"] == "export default 'branch one';\n"
    assert files["src/util.ts"] == "export const util = 9;\n"
    assert "src/styles.css" not in files

    read = admin_client.get(
        f"{_BASE}/{app.id}/files", headers=headers, params={"path": "src/util.ts"}
    )
    assert read.status_code == 200, read.text
    assert read.json()["content"] == "export const util = 9;\n"

    main = _get(admin_client, app.id)
    assert main["source_files"] == _FILES
    assert main["revision"] == 1


def test_audit_records_changed_and_deleted_paths(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.assets.provenance_operations import ProvenanceOperation

    app = _app(db_session, project)
    response = _patch(
        admin_client,
        app,
        patch=_patch_text("src/util.ts", "export const util = 1;", "export const util = 2;"),
        delete_paths=["src/styles.css"],
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    rows = db_session.exec(
        select(ProvenanceOperation).where(ProvenanceOperation.asset_id == app.id)
    ).all()
    metadata = [row.metadata_json for row in rows if "changed_paths" in row.metadata_json]
    assert metadata[0]["changed_paths"] == ["src/util.ts"]
    assert metadata[0]["deleted_paths"] == ["src/styles.css"]


@pytest.mark.parametrize(
    "patch",
    [
        _patch_text("src/big.ts", "export const v3 = 3;", "export const v3 = 'z';"),
        _git_diff("src/big.ts", "export const v3 = 3;", "export const v3 = 'z';"),
    ],
    ids=["envelope", "unified-diff"],
)
def test_rest_route_and_agent_tool_produce_identical_trees(
    admin_client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    patch: str,
) -> None:
    rest_app = _app(db_session, project)
    tool_app = _app(db_session, project)
    upsert = {"src/new.ts": "export {};\n"}

    rest = _patch(
        admin_client, rest_app, patch=patch, files_upsert=upsert, delete_paths=["src/styles.css"]
    )
    assert rest.status_code == 200, rest.text
    tool = ControlAppWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(tool_app.id),
    )
    with acting_as(admin_user, project.tenant_id):
        first = asyncio.run(
            tool.execute(
                {
                    "action": "update_files",
                    "guide_key": building_guide()["guide_key"],
                    "expected_revision": 1,
                    "files_upsert": upsert,
                    "delete_paths": ["src/styles.css"],
                }
            )
        )
    assert "error" not in first, first
    with acting_as(admin_user, project.tenant_id):
        second = asyncio.run(
            tool.execute(
                {
                    "action": "apply_patch",
                    "guide_key": building_guide()["guide_key"],
                    "expected_revision": 2,
                    "patch": patch,
                }
            )
        )
    assert "error" not in second, second

    db_session.expire_all()
    tool_row = db_session.get(AppWorkspace, tool_app.id)
    assert tool_row.source_files == rest.json()["source_files"]
    assert tool_row.source_directories == rest.json()["source_directories"]
    assert tool_row.dependencies == rest.json()["dependencies"]
    assert tool_row.source_files["src/big.ts"] == _FILES["src/big.ts"].replace(
        "v3 = 3;", "v3 = 'z';"
    )


def test_agent_tool_error_for_a_non_patch_shows_both_formats(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    app = _app(db_session, project)
    tool = ControlAppWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(app.id),
    )

    with acting_as(admin_user, project.tenant_id):
        result = asyncio.run(
            tool.execute(
                {
                    "action": "apply_patch",
                    "guide_key": building_guide()["guide_key"],
                    "expected_revision": 1,
                    "patch": "set the title to New",
                }
            )
        )

    error = result["error"]
    assert "neither a unified diff" in error
    assert "--- a/src/App.tsx\n+++ b/src/App.tsx\n@@ -1,2 +1,2 @@" in error
    assert "*** Begin Patch\n*** Update File: src/App.tsx" in error
    assert "Never resend unchanged files" in error
