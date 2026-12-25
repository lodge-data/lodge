"""Workspace listings must hide managed-pipeline test-run files.

Test runs stamp the files they stage and generate with
``metadata.test_run = true``. Those rows stay fetchable by id from the run
panel, but the workspace gallery, catalog, counts, and facets must not show
them as permanent project files.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import (
    AssetKind,
    count_project_assets,
    kind_facet_counts,
    list_project_assets,
)
from backend.modules.assets.workspace_catalog import (
    count_catalog_assets,
    list_catalog_assets,
)
from backend.tests.unit.apps.workspace_service_test_helpers import _make_project, _make_user

pytestmark = pytest.mark.unit


def _file(
    db_session: Session,
    project: Project,
    *,
    name: str,
    metadata: dict | None,
) -> FileAsset:
    file_asset = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        filename=f"{name}.csv",
        content_type="text/csv",
        size_bytes=16,
        blob_key=f"files/{project.id}/{uuid.uuid4()}.bin",
        extra_metadata=metadata,
    )
    db_session.add(file_asset)
    db_session.flush()
    return file_asset


def _seed_files(db_session: Session) -> tuple[Project, FileAsset, FileAsset, FileAsset]:
    user = _make_user(db_session)
    project = _make_project(db_session, user.id)
    visible = _file(db_session, project, name="permanent_export", metadata=None)
    # ``test_run: False`` and marker-free metadata must both stay visible;
    # only a literal true marker hides the row.
    also_visible = _file(
        db_session,
        project,
        name="real_run_export",
        metadata={"test_run": False, "source": "managed_pipeline_run_input"},
    )
    hidden = _file(
        db_session,
        project,
        name="run_query",
        metadata={
            "test_run": True,
            "run_node_id": str(uuid.uuid4()),
            "source": "managed_pipeline_run_input",
        },
    )
    db_session.commit()
    return project, visible, also_visible, hidden


def test_workspace_catalog_gallery_listing_excludes_test_run_files(
    db_session: Session,
) -> None:
    project, visible, also_visible, hidden = _seed_files(db_session)

    listed = list_project_assets(db_session, project.id, kinds=[AssetKind.FILE])

    listed_ids = {descriptor.id for descriptor in listed}
    assert visible.id in listed_ids
    assert also_visible.id in listed_ids
    assert hidden.id not in listed_ids


def test_workspace_catalog_counts_and_facets_exclude_test_run_files(
    db_session: Session,
) -> None:
    project, _visible, _also_visible, _hidden = _seed_files(db_session)

    assert count_project_assets(db_session, project.id, kinds=[AssetKind.FILE]) == 2
    assert kind_facet_counts(db_session, project.id)[AssetKind.FILE] == 2


def test_workspace_catalog_cross_project_listing_excludes_test_run_files(
    db_session: Session,
) -> None:
    project, visible, also_visible, hidden = _seed_files(db_session)

    rows = list_catalog_assets(
        db_session, kinds=[AssetKind.FILE], project_ids=[project.id]
    )

    catalog_ids = {descriptor.id for descriptor, _project_name in rows}
    assert visible.id in catalog_ids
    assert also_visible.id in catalog_ids
    assert hidden.id not in catalog_ids
    assert (
        count_catalog_assets(
            db_session, kinds=[AssetKind.FILE], project_ids=[project.id]
        )
        == 2
    )


def test_workspace_catalog_name_search_excludes_test_run_files(
    db_session: Session,
) -> None:
    """The workspace q-search path goes through the same union, so a test
    artifact cannot resurface via an exact name match."""

    project, _visible, _also_visible, hidden = _seed_files(db_session)

    hits = list_project_assets(
        db_session,
        project.id,
        kinds=[AssetKind.FILE],
        q="run_query",
        q_refs=None,
    )

    assert hidden.id not in {descriptor.id for descriptor in hits}
