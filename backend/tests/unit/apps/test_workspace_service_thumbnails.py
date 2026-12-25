"""Thumbnail hint tests for the workspace asset service."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.thumbnails import WorkspaceThumbnail
from backend.modules.assets import AssetKind, list_project_assets
from backend.tests.unit.apps.workspace_service_test_helpers import (
    _make_project,
    _make_user,
    _seed_heterogeneous_project,
)

pytestmark = pytest.mark.unit


class TestThumbnailHints:
    """The descriptor's ``thumbnail`` field carries cheap kind-specific
    extras the gallery uses for content-aware thumbnails."""

    def test_transform_thumbnail_carries_kind_and_source(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        result = list_project_assets(db_session, project.id, kinds=[AssetKind.TRANSFORM])[0]
        thumb = result.thumbnail
        assert thumb is not None
        assert thumb.content_format == "sql"
        assert thumb.source_code == "select * from survey_results"

    def test_network_thumbnail_carries_source_type(self, db_session: Session) -> None:
        from backend.models.workspaces.network import NetworkWorkspace

        user = _make_user(db_session)
        project = _make_project(db_session, user.id)
        ws = NetworkWorkspace(project_id=project.id, name="entities-net", source_type="entities")
        db_session.add(ws)
        db_session.flush()

        results = list_project_assets(db_session, project.id, kinds=[AssetKind.NETWORK_WORKSPACE])

        assert len(results) == 1
        thumb = results[0].thumbnail
        assert thumb is not None
        assert thumb.source_type == "entities"

    def test_other_kinds_get_no_thumbnail_hint(self, db_session: Session) -> None:
        # Documents can carry MIME/text hints, and datatables only carry
        # schema hints when real column metadata exists. The seeded
        # datatable has no columns, so it should stay hintless alongside
        # generic entity rows.
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id)
        for r in results:
            if r.kind in {
                AssetKind.NETWORK_WORKSPACE,
                AssetKind.DOCUMENT,
                AssetKind.TRANSFORM,
            }:
                continue
            assert r.thumbnail is None

    def test_inherited_main_screenshot_is_visible_inside_branch(
        self, db_session: Session
    ) -> None:
        user = _make_user(db_session)
        project = _make_project(db_session, user.id)
        workspace = AppWorkspace(
            project_id=project.id,
            name="inherited app",
            source_files={"App.tsx": "export default () => null;"},
        )
        branch = ProjectBranch(project_id=project.id, name="preview-branch")
        db_session.add_all([workspace, branch])
        db_session.flush()

        captured_at = datetime.now(timezone.utc)
        db_session.add(
            WorkspaceThumbnail(
                project_id=project.id,
                workspace_kind="app",
                workspace_id=workspace.id,
                object_key="workspace-thumbnails/test/app/inherited",
                source_updated_at=workspace.updated_at,
                captured_at=captured_at,
            )
        )
        db_session.flush()

        with selected_branch_scope(branch.id):
            assets = list_project_assets(
                db_session,
                project.id,
                kinds=[AssetKind.APP_WORKSPACE],
            )

        assert len(assets) == 1
        assert assets[0].screenshot_url == (
            f"/api/workspace-thumbnails/app/{workspace.id}?v={int(captured_at.timestamp())}"
        )
        assert assets[0].screenshot_captured_at == captured_at
