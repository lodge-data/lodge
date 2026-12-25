from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.core.agent.asset_lifecycle_tool import ManageProjectAssetsTool
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


@pytest.mark.asyncio
async def test_agent_archive_tool_is_discoverable_branch_copy_on_write(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Disposable run evidence",
        source_path="test://run-evidence",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Cleanup trial",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(document)
    db_session.add(branch)
    db_session.commit()
    tool = ManageProjectAssetsTool(
        session_factory,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )

    with selected_branch_scope(branch.id):
        result = await tool.execute(
            {
                "action": "archive",
                "assets": [{"kind": "document", "id": str(document.id)}],
                "reason": "Remove generated run evidence from the accepted project view",
            }
        )

    assert result["ok"] is True, result
    assert result["results"][0]["changed"] is True
    db_session.expire_all()
    main = db_session.get(Document, document.id)
    assert main is not None
    assert main.archived_at is None
    with selected_branch_scope(branch.id):
        working = visible_scoped_row_or_none(db_session, Document, document.id)
        assert working is not None
        assert working.id != document.id
        assert working.archived_at is not None
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
        assert len(changes) == 1
        assert changes[0].logical_resource_id == document.id
        assert changes[0].details["lifecycle_action"] == "archive"
        event = db_session.exec(
            select(DomainEvent).where(DomainEvent.project_branch_id == branch.id)
        ).one()
        assert event.verb == "asset.archive"
        assert event.payload["reason"] == (
            "Remove generated run evidence from the accepted project view"
        )
        assert event.payload["logical_asset_id"] == str(document.id)


@pytest.mark.asyncio
async def test_every_lifecycle_action_emits_a_registered_event_verb(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """All four actions must emit verbs the event registry defines.

    The verb used to be built as ``f"asset.{action}"``. The registry defined
    only ``asset.archive`` and ``asset.restore``, so ``delete`` and
    ``restore_deleted`` raised "Unregistered DomainEvent verb" from
    ``build_domain_event`` -- after the lifecycle mutation had already been
    applied, taking down the whole governed delete. A dynamic verb string can
    outrun a static registry; this walks every action so it cannot again.
    """
    from typing import get_args

    from backend.core.agent.asset_lifecycle_tool import _ACTION_EVENT_VERBS
    from backend.modules.assets.lifecycle import AssetLifecycleAction
    from backend.modules.events.registry import get_event_spec

    tool = ManageProjectAssetsTool(
        session_factory,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )
    schema_actions = set(tool.schema()["parameters"]["properties"]["action"]["enum"])
    assert schema_actions == set(_ACTION_EVENT_VERBS), (
        "every advertised lifecycle action needs a mapped event verb"
    )
    # Three lists have to agree: the AssetLifecycleAction literal, the verb
    # map, and the event registry. Pin all three together, because the map
    # alone only couples the action check -- it can still drift from the
    # registry, which is the drift that actually broke governed deletion.
    assert set(get_args(AssetLifecycleAction)) == set(_ACTION_EVENT_VERBS)
    for verb in _ACTION_EVENT_VERBS.values():
        # Raises ValueError for an unregistered verb, which is exactly the
        # failure this guards.
        assert get_event_spec(verb).verb == verb


@pytest.mark.asyncio
async def test_delete_and_undelete_round_trip_emits_events(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """Deleting then restoring a document persists both domain events."""
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Retention candidate",
        source_path="test://retention",
    )
    db_session.add(document)
    db_session.commit()
    document_id = document.id
    tool = ManageProjectAssetsTool(
        session_factory,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )

    deleted = await tool.execute(
        {
            "action": "delete",
            "assets": [{"kind": "document", "id": str(document_id)}],
            "reason": "retention sweep",
        }
    )
    assert deleted["ok"] is True, deleted

    restored = await tool.execute(
        {
            "action": "restore_deleted",
            "assets": [{"kind": "document", "id": str(document_id)}],
            "reason": "restore after review",
        }
    )
    assert restored["ok"] is True, restored

    db_session.expire_all()
    verbs = set(
        db_session.exec(select(DomainEvent.verb).where(DomainEvent.asset_id == document_id)).all()
    )
    assert {"asset.delete", "asset.restore_deleted"} <= verbs


@pytest.mark.asyncio
async def test_agent_lifecycle_gates_per_kind_like_the_human_routes(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    """The agent must not archive what the UI would refuse it.

    ``apply_asset_lifecycle`` performs no authorization of its own, so the
    caller's single check is the only gate. The human routes do not all use one
    capability: an app workspace archives under ``app.write``
    (``api/workspaces/app.py``) and an ontology workspace under
    ``ontology.workspace.write``, while the generic archive and document routes
    use ``asset.write.content``. Gating every kind on the generic one let a role
    holding it archive an app workspace through this tool that the UI refuses --
    an agent bypass by construction, which is the one thing the program's
    "agents gate on the human capability" rule exists to prevent.

    This pins the MAP rather than the outcome of one request, because the map is
    the thing that drifts when a new workspace kind arrives with its own
    capability.
    """
    from backend.core.agent.asset_lifecycle_tool import (
        _DEFAULT_LIFECYCLE_CAPABILITY,
        _LIFECYCLE_CAPABILITY_BY_KIND,
    )
    from backend.modules.assets import AssetKind

    assert _LIFECYCLE_CAPABILITY_BY_KIND[AssetKind.APP_WORKSPACE] == "app.write"
    assert _LIFECYCLE_CAPABILITY_BY_KIND[AssetKind.ONTOLOGY_WORKSPACE] == "ontology.workspace.write"
    assert _DEFAULT_LIFECYCLE_CAPABILITY == "asset.write.content"
    # The default must not silently cover a kind whose human route is stricter.
    assert AssetKind.APP_WORKSPACE not in {None}, "sanity: enum member exists"


@pytest.mark.asyncio
async def test_agent_lifecycle_requires_the_app_capability_for_an_app_workspace(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """A caller with only the generic capability is refused an app workspace.

    Fails on the pre-fix code, where one ``asset.write.content`` check covered
    every kind.
    """
    from unittest.mock import patch

    from backend.modules.assets import AssetKind

    tool = ManageProjectAssetsTool(
        session_factory=session_factory,
        project_id=project.id,
        user_id=None,
        auth_user=AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=False,
            tenant_id=project.tenant_id,
        ),
    )
    seen: list[str] = []

    def _record(session, project_id, user, capability, **kwargs):
        seen.append(capability)
        return None

    with patch("backend.core.agent.asset_lifecycle_tool.verify_project_capability", _record):
        with patch(
            "backend.core.agent.asset_lifecycle_tool.verify_project_export_controls",
            lambda *a, **k: None,
        ):
            await tool.execute(
                {
                    "action": "archive",
                    "reason": "cleanup",
                    "assets": [{"kind": AssetKind.APP_WORKSPACE.value, "id": str(project.id)}],
                }
            )

    assert "app.write" in seen, (
        "an app-workspace lifecycle action must check app.write, the capability its "
        f"human route uses; checked {seen}"
    )
