"""Regressions found while verifying the copy-on-write rollout.

Wiring copy-on-write into a write path changes two things at once: the row a
caller ends up holding, and the return value of the helper it called. Each
test here pins one place where that shift silently corrupted the result rather
than raising, so the damage was invisible until a merge or a provenance read.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.agent.document_workspace.tool import DocumentWorkspaceControlTool
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.projection.contract import ProjectionEnvelope, start_projection_run
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.ontology.source_entities.contribution_projection import (
    project_source_entity_contribution,
)
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.usefixtures("async_redis", "redis_client")


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _envelope(
    session: Session,
    project: Project,
    *,
    source_kind: AssetKind = AssetKind.DOCUMENT,
) -> ProjectionEnvelope:
    _run, envelope = start_projection_run(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=source_kind,
        source_asset_id=uuid.uuid4(),
        projector_id="test_projector",
        write_scope=f"test:{project.id}",
    )
    return envelope


# ---------------------------------------------------------------------------
# The agent's docx edits echo a real blob etag
# ---------------------------------------------------------------------------

_DOCX_BEFORE = b"PK\x03\x04before-the-edit"
_DOCX_AFTER = b"PK\x03\x04after-the-edit"


def _seed_docx_workspace(session: Session, project: Project) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Docx memo",
        materialized_text="",
        legacy_blocknote_json={},
        settings_json={},
    )
    workspace.blob_key = f"document-workspaces/{workspace.id}/v-seed.docx"
    workspace.blob_etag = "seed-etag"
    workspace.format = "docx"
    workspace.size_bytes = len(_DOCX_BEFORE)
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    get_object_storage().put(
        workspace.blob_key,  # type: ignore[arg-type]
        _DOCX_BEFORE,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    return workspace


@pytest.mark.asyncio
async def test_agent_docx_edit_reports_the_etag_it_actually_wrote(
    session_factory: Any,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The edit event must carry the new blob etag, not a repr of the revision.

    ``persist_new_docx_revision`` grew a second return value when the docx save
    path learned to fork into a branch. A caller that kept binding the whole
    result to ``new_etag`` still ran, still saved the document, and still
    emitted an event -- it just stamped the stringified tuple everywhere the
    etag belonged, so provenance and the agent's own reply named a value that
    matches nothing in the workspace row.
    """

    import backend.core.wopi.uno_client as uno_client

    workspace = _seed_docx_workspace(db_session, project)

    def _fake_append(input_bytes: bytes, *, text: str, style: str | None = None) -> bytes:
        return _DOCX_AFTER

    monkeypatch.setattr(uno_client, "append_paragraph", _fake_append)

    auth_user = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=admin_user.is_admin,
    )
    tool = DocumentWorkspaceControlTool(session_factory, project.id, admin_user.id, auth_user)
    result = await tool.execute(
        {
            "action": "append_text",
            "workspace_id": str(workspace.id),
            "text": "appended by agent",
        }
    )
    assert "error" not in result, result

    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed is not None
    event = db_session.exec(
        select(DomainEvent)
        .where(DomainEvent.verb == "document_workspace.agent_edit")
        .where(DomainEvent.asset_id == workspace.id)
    ).one()
    assert event.payload["blob_etag"] == refreshed.blob_etag
    # A repr would also be a str, so pin the shape the column promises.
    uuid.UUID(event.payload["blob_etag"])


# ---------------------------------------------------------------------------
# A keeper passed among its own victims survives the fork
# ---------------------------------------------------------------------------


def _merge(
    session: Session, project: Project, keeper_id: uuid.UUID, duplicate_ids: list[uuid.UUID]
) -> Entity:
    with system_scope(session):
        return merge_entity_batch(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper_id,
            duplicate_entity_ids=duplicate_ids,
            actor_id=None,
            canonical_name=None,
            note="same person",
        ).keeper


def test_keeper_listed_among_its_victims_is_not_retired_in_a_branch(
    db_session: Session,
    project: Project,
) -> None:
    """The keeper is never merged away, before or after copy-on-write renames it.

    A merge that names the keeper among its duplicates is refused outright.
    Inside a branch the keeper is forked to a working copy with a new id; the
    copy must stay live as the survivor while only the real duplicate is
    hidden behind it.
    """

    envelope = _envelope(db_session, project)
    keeper = create_entity(
        db_session,
        project.id,
        "person",
        "Ada Lovelace",
        projection_envelope=envelope,
    )
    other = create_entity(
        db_session,
        project.id,
        "person",
        "Ada L.",
        projection_envelope=envelope,
    )
    db_session.commit()
    keeper_logical_id = keeper.id
    other_id = other.id

    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        with pytest.raises(InvalidResolutionDecisionError):
            _merge(db_session, project, keeper_logical_id, [keeper_logical_id, other_id])
        merged = _merge(db_session, project, keeper_logical_id, [other_id])
        db_session.flush()
        assert merged.project_branch_id == branch.id
        assert merged.id != keeper_logical_id
        assert merged.archived_at is None

        survivors = survivor_ids(
            db_session, project_id=project.id, entity_ids=[keeper_logical_id, other_id]
        )
        assert survivors[keeper_logical_id] == keeper_logical_id
        assert survivors[other_id] == merged.id
        # Nothing was retired as a deletion: the duplicate is hidden by membership.
        deleted = db_session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == "entity")
            .where(ProjectBranchChange.change_type == "deleted")
            .execution_options(include_all_project_branches=True)
        ).all()
        assert {change.logical_resource_id for change in deleted} == set()


@pytest.mark.usefixtures("acting_admin")
def test_projecting_a_contribution_onto_a_main_entity_follows_the_fork(
    db_session: Session,
    project: Project,
) -> None:
    """The projector must bind the contribution to the row the merge wrote.

    ``merge_entity`` forks an inherited entity and returns the copy. The
    projector discarded that return and kept its own local, so the mention
    count, aliases and properties landed on the branch copy while the
    contribution, its document-contribution row and every property provenance
    record still named Main's entity: a graph the branch cannot read.
    """

    # A datatable source: a document source additionally requires a hard
    # identifier match before it may merge across source documents, which is a
    # different rule than the one under test.
    envelope = _envelope(db_session, project, source_kind=AssetKind.DATATABLE)
    existing = create_entity(
        db_session,
        project.id,
        "person",
        "Katherine Johnson",
        projection_envelope=envelope,
    )
    db_session.commit()
    main_entity_id = existing.id

    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        branch_envelope = _envelope(db_session, project, source_kind=AssetKind.DATATABLE)
        contribution = OntologyEntityContribution(
            project_id=project.id,
            tenant_id=project.tenant_id,
            source_asset_kind=branch_envelope.source.asset_kind.value,
            source_asset_id=branch_envelope.source.asset_id,
            contribution_key="row-1",
            extractor_id="test_extractor",
            entity_type="person",
            entity_name="Katherine Johnson",
            entity_properties={"role": "mathematician"},
            write_scope=branch_envelope.write_scope,
        )
        db_session.add(contribution)
        db_session.flush()

        outcome = project_source_entity_contribution(
            db_session,
            contribution=contribution,
            projection_envelope=branch_envelope,
        )
        db_session.flush()

    assert outcome.merged is True
    assert outcome.entity.project_branch_id == branch.id
    assert outcome.entity.id != main_entity_id
    assert contribution.canonical_entity_id == outcome.entity.id
    assert "mathematician" in str(outcome.entity.properties)


def test_merging_a_main_entity_in_a_branch_leaves_mains_row_alone(
    db_session: Session,
    project: Project,
) -> None:
    """The Main keeper and victim both survive; only the branch sees the merge."""

    envelope = _envelope(db_session, project)
    keeper = create_entity(
        db_session, project.id, "person", "Grace Hopper", projection_envelope=envelope
    )
    victim = create_entity(
        db_session, project.id, "person", "G. Hopper", projection_envelope=envelope
    )
    db_session.commit()
    keeper_id, victim_id = keeper.id, victim.id

    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        merged = _merge(db_session, project, keeper_id, [victim_id])
        db_session.flush()
        merged_id = merged.id
        in_branch = survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id])

    db_session.expire_all()
    main_rows = db_session.exec(
        select(Entity)
        .where(Entity.id.in_([keeper_id, victim_id]))  # type: ignore[attr-defined]
        .where(Entity.project_branch_id.is_(None))  # type: ignore[attr-defined]
        .execution_options(include_all_project_branches=True)
    ).all()
    assert {row.id for row in main_rows} == {keeper_id, victim_id}
    # Main's rows are live and unmerged; only the branch maps the victim away.
    assert all(row.archived_at is None for row in main_rows)
    assert in_branch == {victim_id: merged_id}
    assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
        victim_id: victim_id
    }


def test_merging_a_working_copy_victim_keeps_a_promotable_branch(
    db_session: Session,
    project: Project,
) -> None:
    """A merged working copy is hidden by membership, not left half-deleted.

    Resolution often edits both candidates before choosing a winner, so the
    victim is already a branch working copy when it is merged away. The copy
    must stay a consistent row (a commit naming it still finds it at
    promotion), be hidden behind the keeper's branch copy, and be recorded in
    the merge history; Main's rows stay as they were.
    """

    envelope = _envelope(db_session, project)
    keeper = create_entity(
        db_session, project.id, "organization", "Acme", projection_envelope=envelope
    )
    victim = create_entity(
        db_session, project.id, "organization", "Acme Inc.", projection_envelope=envelope
    )
    db_session.commit()
    keeper_logical_id = keeper.id
    victim_logical_id = victim.id

    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        victim_copy = ensure_branch_entity(db_session, victim)
        victim_copy_id = victim_copy.id
        merged_keeper = _merge(db_session, project, keeper_logical_id, [victim_copy_id])
        db_session.flush()
        merged_keeper_id = merged_keeper.id
        survivors = survivor_ids(db_session, project_id=project.id, entity_ids=[victim_copy_id])

    assert survivors == {victim_copy_id: merged_keeper_id}
    history = db_session.exec(
        select(EntityMergeHistory)
        .where(EntityMergeHistory.retired_entity_id == victim_copy_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert history.keeper_entity_id == merged_keeper_id
    copy_row = db_session.exec(
        select(Entity)
        .where(Entity.id == victim_copy_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert copy_row.project_branch_id == branch.id
    change = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.resource_kind == "entity")
        .where(ProjectBranchChange.resource_id == victim_copy_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    # The change still names a row that exists, so promotion cannot fail on it.
    assert change.change_type == "updated"
    assert change.logical_resource_id == victim_logical_id
    assert change.details.get("base_fingerprint")
    main_victim = db_session.get(Entity, victim_logical_id)
    assert main_victim is not None
    assert main_victim.archived_at is None


# ---------------------------------------------------------------------------
# Deleting an already-archived asset in a branch still records the deletion
# ---------------------------------------------------------------------------


def test_deleting_an_already_archived_asset_in_a_branch_records_the_deletion(
    db_session: Session,
    project: Project,
) -> None:
    """A delete is expressed as the branch change, not as the archived stamp.

    Routing the DELETE routes through the lifecycle helper made the branch path
    depend on ``archived_at`` actually moving. For an asset already archived on
    Main nothing moved, so the route answered 204 while recording nothing --
    and the merge left Main's row standing.
    """

    workspace = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Ops board",
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    logical_id = workspace.id

    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        apply_asset_lifecycle(
            db_session,
            kind=AssetKind.ONTOLOGY_WORKSPACE,
            asset_id=logical_id,
            project_id=project.id,
            action="delete",
            actor_id=None,
        )
        db_session.flush()

    change = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.resource_kind == AssetKind.ONTOLOGY_WORKSPACE.value)
        .where(ProjectBranchChange.logical_resource_id == logical_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert change.change_type == "deleted"


def test_archiving_an_already_archived_asset_in_a_branch_stays_a_no_op(
    db_session: Session,
    project: Project,
) -> None:
    """The delete carve-out must not turn every reversible action into a write."""

    workspace = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Ops board",
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)

    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        result = apply_asset_lifecycle(
            db_session,
            kind=AssetKind.ONTOLOGY_WORKSPACE,
            asset_id=workspace.id,
            project_id=project.id,
            action="archive",
            actor_id=None,
        )
        db_session.flush()
    assert result.changed is False

    changes = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.change_type == "deleted")
        .execution_options(include_all_project_branches=True)
    ).all()
    assert changes == []
