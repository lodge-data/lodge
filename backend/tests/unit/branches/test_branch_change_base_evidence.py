"""A branch edit's branch point survives every later write, and rebase can
recover or resolve one that was lost.

Copy-on-write records ``base_fingerprint`` and ``base_snapshot`` on the ledger
row the moment a working copy is forked. Every later write to that copy
re-upserts the row, and the upserts replaced ``details`` wholesale, so the
first edit made from a new transaction wiped the branch point. From then on
``main_has_not_diverged`` reported the resource as diverged whether or not
Main had moved, and rebase refused it as "predates base snapshots". A branch
with thirteen such rows had no path to merge except reverting and redoing
the work by hand.
"""

from __future__ import annotations

import importlib
import inspect
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_change_serialization import (
    DELETED_CHANGE_FINGERPRINT,
    change_fingerprint,
)
from backend.modules.project_branches.branch_checks import NAMED_MODELS
from backend.modules.project_branches.branch_conflicts import divergence_conflicts
from backend.modules.project_branches.branches import (
    record_branch_change,
    record_branch_changes_bulk,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.rebase import rebase_branch_edits

pytestmark = pytest.mark.unit


def _branch(db_session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _entity(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
        properties={"role": "founder"},
        source_locator={"url": "https://example.test/ada"},
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def _fork(db_session: Session, branch: ProjectBranch, entity: Entity) -> tuple[Entity, uuid.UUID]:
    """Fork a working copy and end the transaction, as one request would.

    The id is read inside the branch scope: a branch-owned row is invisible
    to a reload that is not scoped to its branch.
    """

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            entity,
            resource_kind="entity",
            display_name=entity.canonical_name,
        )
        db_session.commit()
        return working, working.id


def _change(
    db_session: Session, branch: ProjectBranch, working_id: uuid.UUID
) -> ProjectBranchChange:
    db_session.expire_all()
    return db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.resource_kind == "entity")
        .where(ProjectBranchChange.resource_id == working_id)
    ).one()


def _forget_branch_point(db_session: Session, change: ProjectBranchChange) -> None:
    """Reproduce a ledger row written before this fix kept the branch point."""

    change.details = {"source": "branch_write_guard"}
    db_session.add(change)
    db_session.commit()


def _entry(change: ProjectBranchChange) -> SimpleNamespace:
    """A commit entry as the divergence check sees it after a recommit."""

    return SimpleNamespace(
        resource_kind=change.resource_kind,
        resource_id=change.resource_id,
        logical_resource_id=change.logical_resource_id,
        display_name=change.display_name,
        details=dict(change.details),
    )


# --- the branch point survives later writes --------------------------------


def test_an_edit_in_a_later_transaction_keeps_the_branch_point(
    db_session: Session, project: Project
) -> None:
    """The write guard alone records this edit; it must not erase the fork."""

    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "keep-base-guard")
    working, working_id = _fork(db_session, branch, entity)
    forked = _change(db_session, branch, working_id)
    base_fingerprint = forked.details["base_fingerprint"]
    assert base_fingerprint == scoped_object_fingerprint(entity)

    with selected_branch_scope(branch.id):
        working.properties = {"role": "founder", "company": "Analytical Engines"}
        db_session.add(working)
        db_session.commit()

    change = _change(db_session, branch, working_id)
    assert change.details["source"] == "branch_write_guard"
    assert change.details["base_fingerprint"] == base_fingerprint
    assert change.details["base_snapshot"]["properties"] == {"role": "founder"}
    # The upsert still refreshed the working-tree state of the row.
    with selected_branch_scope(branch.id):
        assert change.after_fingerprint == scoped_object_fingerprint(working)


def test_an_explicit_marker_keeps_the_branch_point(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "keep-base-explicit")
    entity_id, entity_name = entity.id, entity.canonical_name
    working, working_id = _fork(db_session, branch, entity)
    base_fingerprint = _change(db_session, branch, working_id).details["base_fingerprint"]

    with selected_branch_scope(branch.id):
        record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=working_id,
            logical_resource_id=entity_id,
            display_name=entity_name,
            change_type="deleted",
            details={"lifecycle_action": "delete"},
        )
        db_session.commit()

    change = _change(db_session, branch, working_id)
    assert change.change_type == "deleted"
    assert change.details["lifecycle_action"] == "delete"
    assert change.details["base_fingerprint"] == base_fingerprint


def test_a_bulk_marker_keeps_the_branch_point(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "keep-base-bulk")
    entity_id, entity_name = entity.id, entity.canonical_name
    working, working_id = _fork(db_session, branch, entity)
    base_fingerprint = _change(db_session, branch, working_id).details["base_fingerprint"]

    with selected_branch_scope(branch.id):
        record_branch_changes_bulk(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rows=[
                {
                    "resource_kind": "entity",
                    "resource_id": working_id,
                    "logical_resource_id": entity_id,
                    "display_name": entity_name,
                    "change_type": "updated",
                    "details": {"source": "materialization"},
                }
            ],
        )
        db_session.commit()

    change = _change(db_session, branch, working_id)
    assert change.details["source"] == "materialization"
    assert change.details["base_fingerprint"] == base_fingerprint


# --- conversations are not branch content -----------------------------------


def test_a_conversation_written_in_a_branch_is_not_a_branch_change(
    db_session: Session, project: Project, normal_user
) -> None:
    """Its commit entry could never pass a check: the kind has no forkable model."""

    branch = _branch(db_session, project, "conversation-plane")
    with selected_branch_scope(branch.id):
        conversation = Conversation(
            project_id=project.id,
            user_id=normal_user.id,
            title="pressing remove is doing nothing",
            project_branch_id=branch.id,
        )
        db_session.add(conversation)
        db_session.commit()
        conversation.title = "remove flow fixed"
        db_session.add(conversation)
        db_session.add(
            Message(
                conversation_id=conversation.id,
                role="user",
                content="pls commit all the non demo stuff",
                project_branch_id=branch.id,
            )
        )
        db_session.commit()

    kinds = db_session.exec(
        select(col(ProjectBranchChange.resource_kind)).where(
            ProjectBranchChange.branch_id == branch.id
        )
    ).all()
    assert kinds == []
    # The row itself still records where the work happened.
    db_session.refresh(conversation)
    assert conversation.project_branch_id == branch.id


def test_migration_purges_conversation_rows_from_ledger_and_commit_trees() -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0560_purge_conversation_branch_changes"
    )
    source = inspect.getsource(migration.upgrade)

    assert migration.down_revision == "0559"
    for table in ("project_branch_commit_entries", "project_branch_changes"):
        assert f"DELETE FROM {table} WHERE resource_kind = 'conversation'" in source


# --- rebase recovers or resolves a lost branch point --------------------------


def test_rebase_recovers_a_lost_branch_point_while_main_still_matches_the_fork(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "recover-base")
    working, working_id = _fork(db_session, branch, entity)
    with selected_branch_scope(branch.id):
        working.properties = {"role": "founder", "company": "Analytical Engines"}
        db_session.add(working)
        db_session.commit()
    change = _change(db_session, branch, working_id)
    _forget_branch_point(db_session, change)

    # Without a branch point the gate cannot tell an untouched Main from a
    # moved one, so it reports divergence and points at rebase.
    with selected_branch_scope(branch.id):
        before = divergence_conflicts(db_session, branch, [_entry(change)], NAMED_MODELS)
        assert [conflict.reason for conflict in before] == ["main_diverged"]
        assert "branch point was not recorded" in before[0].detail

        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()

    assert len(outcomes) == 1
    assert outcomes[0].rebased is True
    assert outcomes[0].branch_point_recovered is True
    assert outcomes[0].as_row()["branch_point_recovered"] is True
    assert outcomes[0].kept == ["properties"]
    assert outcomes[0].adopted == []

    change = _change(db_session, branch, working_id)
    assert change.details["base_fingerprint"] == scoped_object_fingerprint(entity)
    assert change.details["branch_point_recovered"] is True
    with selected_branch_scope(branch.id):
        db_session.refresh(working)
        assert working.properties["company"] == "Analytical Engines"
        # Recommitting this change is what clears the gate.
        assert divergence_conflicts(db_session, branch, [_entry(change)], NAMED_MODELS) == []


def test_rebase_refuses_a_lost_branch_point_once_main_has_moved(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "lost-base-moved")
    working, working_id = _fork(db_session, branch, entity)
    _forget_branch_point(db_session, _change(db_session, branch, working_id))

    entity.canonical_name = "Augusta Ada King"
    db_session.add(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )

    assert outcomes[0].rebased is False
    assert "resolution" in (outcomes[0].reason or "")
    assert "branch point was not recorded" in (outcomes[0].reason or "")
    # The fork's own fingerprint is what recovery compares against; it is
    # still there, it just no longer matches Main.
    assert _change(db_session, branch, working_id).before_fingerprint


@pytest.mark.parametrize(
    ("keep", "decided", "final_name"),
    [
        ("branch", "kept", "Ada Lovelace (branch)"),
        ("main", "adopted", "Augusta Ada King"),
    ],
)
def test_a_resolution_settles_a_lost_branch_point(
    db_session: Session, project: Project, keep: str, decided: str, final_name: str
) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, f"resolve-{keep}")
    working, working_id = _fork(db_session, branch, entity)
    with selected_branch_scope(branch.id):
        working.canonical_name = "Ada Lovelace (branch)"
        db_session.add(working)
        db_session.commit()
    change = _change(db_session, branch, working_id)
    _forget_branch_point(db_session, change)

    entity.canonical_name = "Augusta Ada King"
    db_session.add(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session,
            branch=branch,
            named_models=NAMED_MODELS,
            actor_id=None,
            resolutions={change.id: keep},
        )
        db_session.commit()
        db_session.refresh(working)

    assert outcomes[0].rebased is True
    assert outcomes[0].resolved_with == keep
    assert getattr(outcomes[0], decided) == ["canonical_name"]
    assert working.canonical_name == final_name
    change = _change(db_session, branch, working_id)
    assert change.details["resolved_with"] == keep
    assert change.details["base_fingerprint"] == scoped_object_fingerprint(entity)
    with selected_branch_scope(branch.id):
        assert divergence_conflicts(db_session, branch, [_entry(change)], NAMED_MODELS) == []


def test_a_resolution_decides_a_genuine_field_conflict(
    db_session: Session, project: Project
) -> None:
    """With a branch point present, only the contested field is decided."""

    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "resolve-conflict")
    working, working_id = _fork(db_session, branch, entity)
    with selected_branch_scope(branch.id):
        working.canonical_name = "Ada Lovelace (branch)"
        db_session.add(working)
        db_session.commit()
    change = _change(db_session, branch, working_id)

    entity.canonical_name = "Augusta Ada King"
    entity.properties = {"role": "founder", "born": 1815}
    db_session.add(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        unresolved = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        assert unresolved[0].conflicted == ["canonical_name"]

        outcomes = rebase_branch_edits(
            db_session,
            branch=branch,
            named_models=NAMED_MODELS,
            actor_id=None,
            resolutions={change.id: "branch"},
        )
        db_session.commit()
        db_session.refresh(working)

    assert outcomes[0].rebased is True
    assert outcomes[0].resolved_with == "branch"
    assert outcomes[0].kept == ["canonical_name"]
    # The uncontested Main edit still arrived.
    assert outcomes[0].adopted == ["properties"]
    assert working.canonical_name == "Ada Lovelace (branch)"
    assert working.properties == {"role": "founder", "born": 1815}


def test_keeping_main_for_a_branch_delete_is_refused(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "resolve-delete")
    working, working_id = _fork(db_session, branch, entity)
    change = _change(db_session, branch, working_id)
    change.change_type = "deleted"
    db_session.add(change)
    db_session.commit()

    entity.canonical_name = "Augusta Ada King"
    db_session.add(entity)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session,
            branch=branch,
            named_models=NAMED_MODELS,
            actor_id=None,
            resolutions={change.id: "main"},
        )

    assert outcomes[0].rebased is False
    assert "revert" in (outcomes[0].reason or "")


def test_rebase_rejects_resolutions_it_cannot_honour(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "resolve-invalid")
    working, working_id = _fork(db_session, branch, entity)
    change = _change(db_session, branch, working_id)

    with selected_branch_scope(branch.id):
        with pytest.raises(ValueError, match="not copy-on-write edits"):
            rebase_branch_edits(
                db_session,
                branch=branch,
                named_models=NAMED_MODELS,
                actor_id=None,
                resolutions={uuid.uuid4(): "branch"},
            )
        with pytest.raises(ValueError, match="'branch' or 'main'"):
            rebase_branch_edits(
                db_session,
                branch=branch,
                named_models=NAMED_MODELS,
                actor_id=None,
                resolutions={change.id: "ours"},
            )


# --- the agent tool carries resolutions through -------------------------------


def _tool(session_factory, project: Project, user: User) -> ProjectBranchTool:
    return ProjectBranchTool(
        session_factory,
        project_id=project.id,
        user_id=user.id,
        auth_user=AuthUser(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )


@pytest.mark.asyncio
async def test_tool_rebase_applies_resolutions(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "tool-resolve")
    working, working_id = _fork(db_session, branch, entity)
    with selected_branch_scope(branch.id):
        working.canonical_name = "Ada Lovelace (branch)"
        db_session.add(working)
        db_session.commit()
    change = _change(db_session, branch, working_id)
    _forget_branch_point(db_session, change)

    entity.canonical_name = "Augusta Ada King"
    db_session.add(entity)
    db_session.commit()

    tool = _tool(session_factory, project, admin_user)
    assert "resolutions" in tool.schema()["parameters"]["properties"]
    with selected_branch_scope(branch.id):
        refused = await tool.execute({"action": "rebase"})
        assert refused["ok"] is True
        assert refused["rebase"]["unresolved"] == 1

        bad = await tool.execute(
            {"action": "rebase", "resolutions": [{"change_id": str(change.id), "keep": "ours"}]}
        )
        assert bad["ok"] is False
        assert "'branch' or 'main'" in bad["error"]

        resolved = await tool.execute(
            {
                "action": "rebase",
                "resolutions": [{"change_id": str(change.id), "keep": "branch"}],
            }
        )
    assert resolved["ok"] is True
    assert resolved["rebase"]["rebased"] == 1
    assert resolved["rebase"]["resources"][0]["resolved_with"] == "branch"
    with selected_branch_scope(branch.id):
        db_session.refresh(working)
        assert working.canonical_name == "Ada Lovelace (branch)"


# --- a rebased deletion can be committed again --------------------------------


def test_a_rebased_deletion_becomes_stageable(db_session: Session, project: Project) -> None:
    """A deletion's fingerprint was a constant, so re-pointing its branch point
    left after == committed: it could never be staged again, the commit tree
    kept the base-less entry, and the branch stayed diverged after every
    rebase. Six deleted entities on the startup-calendar branch sat exactly
    there."""

    entity = _entity(db_session, project)
    branch = _branch(db_session, project, "rebased-deletion")
    working, working_id = _fork(db_session, branch, entity)
    change = _change(db_session, branch, working_id)
    change.change_type = "deleted"
    change.details = {"source": "branch_write_guard", "lifecycle_action": "delete"}
    change.after_fingerprint = change_fingerprint(change.details, change_type="deleted")
    change.committed_fingerprint = change.after_fingerprint
    db_session.add(change)
    db_session.commit()

    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        db_session.commit()

    assert outcomes[0].rebased is True
    assert outcomes[0].branch_point_recovered is True
    change = _change(db_session, branch, working_id)
    assert change.change_type == "deleted"
    assert change.details["base_fingerprint"] == scoped_object_fingerprint(entity)
    # The rebased deletion now reads as modified, so it can be staged and committed.
    assert change.after_fingerprint != change.committed_fingerprint
    assert change.after_fingerprint == change_fingerprint(change.details, change_type="deleted")


def test_deletion_fingerprints_follow_the_branch_point() -> None:
    plain = change_fingerprint({"source": "branch_write_guard"}, change_type="deleted")
    at_a = change_fingerprint({"base_fingerprint": "a"}, change_type="deleted")
    at_b = change_fingerprint({"base_fingerprint": "b"}, change_type="deleted")
    assert plain == DELETED_CHANGE_FINGERPRINT
    assert len({plain, at_a, at_b}) == 3
    # Anything else in details is not content of a deletion.
    assert at_a == change_fingerprint(
        {"base_fingerprint": "a", "rebased_onto_main": True}, change_type="deleted"
    )
