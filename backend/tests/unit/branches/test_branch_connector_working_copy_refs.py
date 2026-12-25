"""A branch pipeline keeps resolving a Main connection the branch has edited.

Editing a Main connection from a branch gives the branch a working copy with
a new id. The branch's pipeline nodes and triggers still hold the Main id,
which the branch's reads now hide, so every primary-key lookup of that id
reported the connection missing.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.api.deps import get_visible_or_404
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.validation.refs import require_project_row
from backend.modules.project_branches.copy_on_write import ensure_working_copy

pytestmark = pytest.mark.unit


def _main_connector_with_branch_copy(
    session: Session, project: Project
) -> tuple[ProjectBranch, uuid.UUID, uuid.UUID]:
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="CRM work")
    main = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Google Drive",
        credentials_encrypted=encrypt_credentials({}),
        config_json={"folder_id": "root"},
        status="active",
    )
    session.add(branch)
    session.add(main)
    session.commit()
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            session, main, resource_kind="connector", display_name="Google Drive"
        )
        working.config_json = {"folder_id": "shared"}
        session.add(working)
        session.commit()
        working_id = working.id
    assert working_id != main.id
    return branch, main.id, working_id


def test_pipeline_ref_to_main_id_resolves_to_branch_copy(
    db_session: Session, project: Project
) -> None:
    branch, main_id, working_id = _main_connector_with_branch_copy(db_session, project)

    with selected_branch_scope(branch.id):
        row = require_project_row(db_session, ConnectorConfig, main_id, project, "connector_id")
        assert row.id == working_id
        assert row.config_json == {"folder_id": "shared"}


def test_main_still_resolves_its_own_connector(db_session: Session, project: Project) -> None:
    _branch, main_id, working_id = _main_connector_with_branch_copy(db_session, project)

    row = require_project_row(db_session, ConnectorConfig, main_id, project, "connector_id")
    assert row.id == main_id
    # Main never sees a branch's working copy.
    with pytest.raises(Exception, match="references a missing row"):
        require_project_row(db_session, ConnectorConfig, working_id, project, "connector_id")


def test_api_lookup_follows_the_branch_copy(db_session: Session, project: Project) -> None:
    branch, main_id, working_id = _main_connector_with_branch_copy(db_session, project)

    with selected_branch_scope(branch.id):
        assert get_visible_or_404(db_session, ConnectorConfig, main_id).id == working_id
        assert get_visible_or_404(db_session, ConnectorConfig, working_id).id == working_id
        with pytest.raises(HTTPException) as missing:
            get_visible_or_404(db_session, ConnectorConfig, uuid.uuid4(), detail="gone")
        assert missing.value.status_code == 404
