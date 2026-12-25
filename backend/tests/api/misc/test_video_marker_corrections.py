"""A person's edit of a pipeline-placed marker corrects the record it links to."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.video import VideoAnnotation, VideoWorkspace
from backend.modules.assets import AssetKind
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.tests.api.misc.test_video_promotion import _promote, _seed_video_file
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = pytest.mark.integration


def test_moving_placed_markers_corrects_the_linked_entity_in_the_same_commit(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    file_asset = _seed_video_file(db_session, project, admin_user)
    video_id = _promote(admin_client, project.id, file_asset.id).json()["assets"][0]["id"]
    workspace_id = admin_client.post(
        f"/api/projects/{project.id}/video-workspaces/open-video/{video_id}"
    ).json()["id"]
    steps = {
        "possessions": {
            "corrected_start_property": "reviewed_start_video_s",
            "corrected_end_property": "reviewed_end_video_s",
        },
        "paint": {"corrected_times_property": "reviewed_paint_touch_times"},
    }
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Game video to possessions",
            "nodes": [
                {
                    "node_key": "records",
                    "node_type": "ontology_query",
                    "config": {"entity_types": ["possession"]},
                },
                *(
                    {
                        "node_key": node_key,
                        "node_type": "video_annotations",
                        "config": {
                            "video_id": video_id,
                            "label": node_key,
                            "start_field": "t",
                            **config,
                        },
                        "dependencies": [{"node_key": "records"}],
                    }
                    for node_key, config in steps.items()
                ),
            ],
        },
    )
    assert created.status_code == 201, created.text
    definition_id = created.json()["id"]
    possession = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="possession",
        canonical_name="Possession 0",
        properties={
            "reviewed_start_video_s": 40.0,
            "reviewed_end_video_s": 55.0,
            "reviewed_paint_touch_times": [48.0, 50.0],
        },
    )
    hidden = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="possession",
        canonical_name="Possession 1",
        properties={"reviewed_paint_touch_times": [70.0]},
    )
    db_session.add_all([possession, hidden])
    db_session.flush()

    def placed(
        node_key: str, start: float, end: float | None = None, entity: Entity = possession
    ) -> VideoAnnotation:
        source = f"pipeline:{definition_id}:{node_key}"
        return VideoAnnotation(
            start_seconds=start,
            end_seconds=end,
            label=node_key,
            entity_id=entity.id,
            source=source,
            placed_by=source,
        )

    tip = placed("possessions", 40.0, 55.0)
    touches = [placed("paint", 48.0), placed("paint", 50.0)]
    other_touch = placed("paint", 70.0, entity=hidden)
    workspace = db_session.get(VideoWorkspace, workspace_id)
    assert workspace is not None
    record_asset_state_write(
        db_session,
        target_kind=AssetKind.VIDEO_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        tenant_id=workspace.tenant_id,
        actor_id=admin_user.id,
        operation_type="pipeline_markers",
        tool_name="managed_pipeline.video_markers",
        unit_key="asset:whole",
        locator={"surface": "timeline"},
        origin_class=ORIGIN_HUMAN_AUTHORED,
    )
    workspace.annotations_json = [m.model_dump(mode="json") for m in (tip, *touches, other_touch)]
    db_session.add(workspace)
    db_session.commit()
    route = f"/api/video-workspaces/{workspace_id}"
    stored = admin_client.get(route).json()["annotations"]

    moved = [
        {**stored[0], "start_seconds": 25.0},
        stored[1],
        stored[3],
    ]
    saved = admin_client.patch(route, json={"annotations": moved})
    assert saved.status_code == 200, saved.text
    tip_after = saved.json()["annotations"][0]
    assert (tip_after["source"], tip_after["placed_by"]) == (None, tip.source)
    db_session.expire_all()
    corrected = db_session.get(Entity, possession.id)
    assert corrected is not None
    assert corrected.properties["reviewed_start_video_s"] == 25.0
    assert corrected.properties["reviewed_end_video_s"] == 55.0
    assert corrected.properties["reviewed_paint_touch_times"] == [48.0]
    assert db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "ontology.entity_profile.update",
            AuditLog.target_id == str(possession.id),
        )
    ).first()

    hidden_id = hidden.id
    defined = define_dimension(db_session, project, "team", ["investigators"])
    restrict_entity(db_session, defined, hidden_id, "investigators")
    db_session.commit()
    before = admin_client.get(route).json()["annotations"]
    refused = admin_client.patch(route, json={"annotations": before[:-1]})
    assert refused.status_code == 404, refused.text
    assert "reviewed_paint_touch_times" in refused.json()["detail"]
    assert admin_client.get(route).json()["annotations"] == before
