"""Every workspace kind that supports agent-driven creation must actually
create a row.

Guards the regression where 5 of 6 ``create_default_workspace`` factory
``model_path`` strings pointed at pre-refactor flat module paths
(``backend.models.spreadsheet`` etc. -> ModuleNotFoundError) and the network
factory omitted the model's required ``source_type`` (NotNullViolation), which
silently broke "open workspace tab" for most kinds with no test coverage.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.workspace_capabilities.registry import _CAPABILITIES
from backend.models.access.users import User
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]

# These workspaces open existing project assets or project-level control
# surfaces; they cannot be created as blank agent workspaces.
_EXPECTED_NO_FACTORY = {"model_studio", "ontology", "transform", "video"}

_CREATABLE = [c for c in _CAPABILITIES if c.create_default_workspace is not None]


def test_non_creatable_workspaces_have_no_factory() -> None:
    missing = {cap.workspace_kind for cap in _CAPABILITIES if cap.create_default_workspace is None}
    assert missing == _EXPECTED_NO_FACTORY


@pytest.mark.parametrize("cap", _CREATABLE, ids=lambda c: c.workspace_kind)
def test_factory_creates_a_blank_workspace(
    cap,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    new_id = cap.create_default_workspace(
        db_session, project.id, admin_user.id, f"test-{cap.workspace_kind}"
    )
    assert isinstance(new_id, uuid.UUID)
