"""The video markers step against the database: the workspace it opens, the
links it writes, what a rerun replaces, and who may run it."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.video_markers_runtime as runtime
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.assets.provenance_operations import ProvenanceOperation
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.video import VideoAsset, VideoWorkspace
from backend.modules.managed_pipelines.agent_task_conversation import auth_user_for
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.property_writeback_lookup import EntityMatch
from backend.tests.api.misc.test_video_promotion import _seed_video_file

pytestmark = pytest.mark.integration

SOURCE = "pipeline:definition:markers"


def _video(db_session: Session, project: Project, user: User) -> VideoAsset:
    source = _seed_video_file(db_session, project, user)
    video = VideoAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Game 1",
        source_file_id=source.id,
        content_type="video/mp4",
        size_bytes=source.size_bytes,
        duration_seconds=600.0,
        created_by=user.id,
    )
    db_session.add(video)
    db_session.commit()
    db_session.refresh(video)
    return video


def _possession(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="possession",
        canonical_name=name,
        properties={},
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def _publish(
    db_session: Session,
    project: Project,
    user: User,
    video: VideoAsset,
    rows: list[dict[str, object]],
) -> runtime.PublishedMarkers:
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        published = runtime.publish_video_markers(
            db_session,
            project=project,
            settings=runtime.VideoMarkerSettings(
                video_id=video.id,
                label="Possession #{n}",
                start_field="start",
                end_field="end",
                entity_type="possession",
                match=EntityMatch("entity_id", "entity_id"),
            ),
            rows=rows,
            user=auth_user_for(user, project),
            source=SOURCE,
            node_key="markers",
            run_id=None,
            run_node_id=None,
        )
        db_session.commit()

    return published


def _markers(db_session: Session, workspace_id: uuid.UUID) -> list[dict[str, object]]:
    workspace = db_session.get(VideoWorkspace, workspace_id)
    assert workspace is not None
    db_session.refresh(workspace)
    return list(workspace.annotations_json)


def test_first_run_opens_the_workspace_and_links_markers_to_their_entities(
    db_session: Session, project: Project, admin_user: User
) -> None:
    video = _video(db_session, project, admin_user)
    first = _possession(db_session, project, "G1 #1")
    published = _publish(
        db_session,
        project,
        admin_user,
        video,
        [
            {"n": 1, "start": 10, "end": 18.5, "entity_id": str(first.id)},
            {"n": 2, "start": 30, "end": None, "entity_id": str(uuid.uuid4())},
            {"n": 3, "start": None, "end": None, "entity_id": None},
        ],
    )

    assert published.video_id == video.id
    assert published.counts["markers"] == 2
    assert published.counts["linked"] == 1
    assert published.counts["unmatched"] == 1
    assert published.counts["rows_without_time"] == 1
    markers = _markers(db_session, published.workspace_id)
    assert [(m["label"], m["start_seconds"], m["end_seconds"]) for m in markers] == [
        ("Possession #1", 10.0, 18.5),
        ("Possession #2", 30.0, None),
    ]
    assert markers[0]["entity_id"] == str(first.id)
    assert markers[1]["entity_id"] is None
    assert {m["source"] for m in markers} == {SOURCE}
    operation = db_session.exec(
        select(ProvenanceOperation).where(
            col(ProvenanceOperation.asset_id) == published.workspace_id
        )
    ).one()
    assert operation.operation_type == "pipeline_markers"


def test_a_rerun_replaces_its_own_markers_and_keeps_everyone_elses(
    db_session: Session, project: Project, admin_user: User
) -> None:
    video = _video(db_session, project, admin_user)
    rows = [
        {"n": 1, "start": 10, "end": 12, "entity_id": None},
        {"n": 2, "start": 40, "end": 41, "entity_id": None},
    ]
    published = _publish(db_session, project, admin_user, video, rows)
    workspace = db_session.get(VideoWorkspace, published.workspace_id)
    assert workspace is not None
    placed = list(workspace.annotations_json)
    # A person adds a marker and edits the second placed one, which makes it theirs.
    human = {"id": str(uuid.uuid4()), "start_seconds": 5.0, "label": "Coach note"}
    edited = {**placed[1], "label": "Fast break, confirmed", "source": None}
    workspace.annotations_json = [human, placed[0], edited]
    db_session.add(workspace)
    db_session.commit()

    rerun = _publish(
        db_session,
        project,
        admin_user,
        video,
        [
            {"n": 1, "start": 11, "end": 13, "entity_id": None},
            {"n": 2, "start": 40, "end": 41, "entity_id": None},
        ],
    )

    assert rerun.counts["replaced"] == 1
    assert rerun.counts["kept"] == 2
    assert rerun.counts["edited_by_people"] == 1
    assert rerun.counts["markers"] == 1
    labels = [(m["label"], m["start_seconds"]) for m in _markers(db_session, rerun.workspace_id)]
    assert labels == [
        ("Coach note", 5.0),
        ("Possession #1", 11.0),
        ("Fast break, confirmed", 40.0),
    ]


def test_an_actor_without_edit_rights_writes_nothing(
    db_session: Session, project: Project, admin_user: User, normal_user: User
) -> None:
    video = _video(db_session, project, admin_user)
    with pytest.raises(ManagedPipelineValidationError, match="may not edit videos"):
        _publish(
            db_session,
            project,
            normal_user,
            video,
            [{"n": 1, "start": 1, "end": None, "entity_id": None}],
        )
    db_session.rollback()
    assert (
        db_session.exec(
            select(VideoWorkspace).where(col(VideoWorkspace.video_id) == video.id)
        ).first()
        is None
    )


def test_a_video_from_another_project_is_refused(
    db_session: Session, project: Project, admin_user: User
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    video = _video(db_session, other, admin_user)
    with pytest.raises(ManagedPipelineValidationError, match="not a live video in this project"):
        _publish(
            db_session,
            project,
            admin_user,
            video,
            [{"n": 1, "start": 1, "end": None, "entity_id": None}],
        )
