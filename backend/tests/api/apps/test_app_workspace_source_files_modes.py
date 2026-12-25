"""source_files modes: an upsert of the named files, or a confirmed whole-tree replacement."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.apps.test_app_workspace_partial_updates import (
    _FILES,
    _app,
    _get,
    _patch,
    _patch_text,
)

pytestmark = pytest.mark.integration


def test_source_files_replaces_only_when_explicitly_requested(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    replacement = {"src/main.tsx": "export {};\n", "src/Only.tsx": "export {};\n"}
    mixed = _patch(
        admin_client,
        app,
        source_files=replacement,
        replace_source_files=True,
        delete_paths=["src/util.ts"],
    )
    assert mixed.status_code == 422
    no_entry = _patch(
        admin_client, app, source_files={"src/Only.tsx": "x\n"}, replace_source_files=True
    )
    assert no_entry.status_code == 422
    assert "must include src/main.tsx" in no_entry.json()["detail"]
    assert _get(admin_client, app.id)["source_files"] == _FILES

    explicit = _patch(admin_client, app, source_files=replacement, replace_source_files=True)
    assert explicit.status_code == 200, explicit.text
    assert explicit.json()["source_files"] == replacement
    assert set(explicit.json()["deleted_paths"]) == set(_FILES) - set(replacement)


def test_source_files_without_replace_upserts_only_the_named_files(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """An agent sent one changed file as source_files and got "source_files must
    include src/main.tsx". Without replace_source_files it is an upsert of the
    files it names, exactly like files_upsert, and deletes nothing."""

    app = _app(db_session, project)

    response = _patch(
        admin_client,
        app,
        source_files={"src/App.tsx": "export default () => <main>two</main>;\n"},
        patch=_patch_text("src/util.ts", "export const util = 1;", "export const util = 2;"),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source_files"] == {
        **_FILES,
        "src/App.tsx": "export default () => <main>two</main>;\n",
        "src/util.ts": "export const util = 2;\n",
    }
    assert set(body["changed_files"]) == {"src/App.tsx", "src/util.ts"}
    assert body["deleted_paths"] == []

    both = _patch(
        admin_client,
        app,
        revision=2,
        source_files={"src/a.ts": "a\n"},
        files_upsert={"src/b.ts": "b\n"},
    )
    assert both.status_code == 422
    assert "files_upsert" in both.json()["detail"]
    with_directories = _patch(
        admin_client, app, revision=2, source_files={"src/a.ts": "a\n"}, source_directories=[]
    )
    assert with_directories.status_code == 422
    assert _get(admin_client, app.id)["revision"] == 2
