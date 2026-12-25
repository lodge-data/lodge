"""A model step's mapping template gives each new prediction table its mapping, and a
newer prediction of the same input takes over the earlier one's entities."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.video import VideoAsset
from backend.modules.modeling.prediction_mappings import (
    TEMPLATE_MAPPING_ID_KEY,
    PredictionMappingError,
    ensure_prediction_mapping,
)
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.support.model_runner_fixtures import (
    VIDEO_BYTES,
    VideoWorld,
    create_video_model,
    upload_file,
    video_world,
)
from backend.tests.support.pipeline_actors import (
    pipeline_actor_scope as pipeline_actor_scope,
)

# A pipeline approves a prediction's mapping as the person who asked for the run.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]

CONFIG = {
    "entity_type": "possession",
    "stratum": "operational",
    "identity_columns": ["possession_key"],
    "name_column": "possession_key",
    "property_mappings": [{"column": "start_seconds", "property": "start_seconds"}],
    "relationship_mappings": [],
}


@pytest.fixture(autouse=True)
def _no_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.api.modeling.routes.dispatch_model_run", lambda *_a, **_k: None)


def _predictions(db_session: Session, project: Project, game: str) -> DataTable:
    frame = pd.DataFrame(
        {"possession_key": [f"{game}-1", f"{game}-2"], "start_seconds": [12.5, 40.0]}
    )
    return ingest(db_session, project, frame, f"predictions_{uuid.uuid4().hex[:6]}")


def _succeeded_run(
    client: TestClient,
    db_session: Session,
    world: VideoWorld,
    table: DataTable,
    *,
    video: VideoAsset | None = None,
) -> ModelRun:
    inputs = [{"role": "prediction", "kind": "video", "video_id": str((video or world.video).id)}]
    response = client.post(
        f"/api/models/{world.model['id']}/runs", json=world.run_body(context=False, inputs=inputs)
    )
    assert response.status_code == 202, response.text
    run = db_session.get(ModelRun, uuid.UUID(response.json()["id"]))
    assert run is not None
    run.status = "succeeded"
    run.output_datatable_id = table.id
    db_session.add(run)
    db_session.commit()
    return run


def _template(db_session: Session, project: Project, table: DataTable) -> TabularOntologyMapping:
    mapping = create_manual_tabular_mapping(
        db_session,
        datatable=table,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        mapping_config=CONFIG,
        title="possessions",
        proposed_by="test",
    )
    db_session.commit()
    return mapping


def test_a_new_input_gets_the_template_and_a_rerun_of_one_takes_its_entities_over(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    first_table = _predictions(db_session, project, "g1")
    template = _template(db_session, project, first_table)
    first_run = _succeeded_run(admin_client, db_session, world, first_table)

    # The template's own table already has it: nothing new is approved.
    assert ensure_prediction_mapping(db_session, run=first_run, template_id=template.id).id == (
        template.id
    )

    # Another video: a fresh mapping from the template, replacing nothing.
    other_video = VideoAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Game 2",
        source_file_id=world.video.source_file_id,
        content_type="video/mp4",
        size_bytes=world.video.size_bytes,
        duration_seconds=5400.0,
        created_by=admin_user.id,
        project_branch_id=None,
    )
    # The unique (branch, source file) pair needs a second file; reuse the
    # first video's bytes under a new file row.
    other_video.source_file_id = uuid.UUID(
        upload_file(admin_client, project, "game2.mp4", VIDEO_BYTES, "video/mp4")
    )
    db_session.add(other_video)
    db_session.commit()
    other_table = _predictions(db_session, project, "g2")
    other_run = _succeeded_run(admin_client, db_session, world, other_table, video=other_video)
    other_mapping = ensure_prediction_mapping(db_session, run=other_run, template_id=template.id)
    db_session.commit()
    assert other_mapping.datatable_id == other_table.id
    assert other_mapping.status == "active"
    assert other_mapping.mapping_config[TEMPLATE_MAPPING_ID_KEY] == str(template.id)
    assert "replaces_mapping_id" not in other_mapping.mapping_config
    assert other_mapping.mapping_config["prediction_input"] == f"video:{other_video.id}"
    assert other_mapping.mapping_config["identity_columns"] == ["possession_key"]

    # A newer prediction of the first video replaces the template's mapping.
    rerun_table = _predictions(db_session, project, "g1")
    rerun = _succeeded_run(admin_client, db_session, world, rerun_table)
    replacement = ensure_prediction_mapping(db_session, run=rerun, template_id=template.id)
    db_session.commit()
    db_session.refresh(template)
    assert replacement.mapping_config["replaces_mapping_id"] == str(template.id)
    assert template.status == "superseded"
    # Asking again is idempotent.
    assert ensure_prediction_mapping(db_session, run=rerun, template_id=template.id).id == (
        replacement.id
    )

    # A third prediction of the first video replaces the second, not the template.
    third_table = _predictions(db_session, project, "g1")
    third = _succeeded_run(admin_client, db_session, world, third_table)
    third_mapping = ensure_prediction_mapping(db_session, run=third, template_id=template.id)
    db_session.commit()
    assert third_mapping.mapping_config["replaces_mapping_id"] == str(replacement.id)


def test_a_new_template_keeps_the_entities_of_every_earlier_prediction(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    """A model upgrade that adds an output column needs a new template; reruns under it still
    take over the earlier mappings, whichever template those came from."""
    world = video_world(admin_client, db_session, project, admin_user)
    first_table = _predictions(db_session, project, "g1")
    old_template = _template(db_session, project, first_table)
    _succeeded_run(admin_client, db_session, world, first_table)

    contract = ingest(
        db_session,
        project,
        pd.DataFrame({"possession_key": ["c-1"], "start_seconds": [1.0], "live_seconds": [0.5]}),
        f"contract_{uuid.uuid4().hex[:6]}",
    )
    new_config = {
        **CONFIG,
        "property_mappings": [
            *CONFIG["property_mappings"],
            {"column": "live_seconds", "property": "live_seconds"},
        ],
    }
    new_template = create_manual_tabular_mapping(
        db_session,
        datatable=contract,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        mapping_config=new_config,
        title="possessions v2",
        proposed_by="test",
    )
    db_session.commit()

    def upgraded_predictions() -> DataTable:
        frame = pd.DataFrame(
            {
                "possession_key": ["g1-1", "g1-2"],
                "start_seconds": [12.5, 40.0],
                "live_seconds": [3.0, 9.0],
            }
        )
        return ingest(db_session, project, frame, f"predictions_{uuid.uuid4().hex[:6]}")

    # The old template's own mapping predates recorded inputs: its table's run identifies it.
    rerun = _succeeded_run(admin_client, db_session, world, upgraded_predictions())
    replacement = ensure_prediction_mapping(db_session, run=rerun, template_id=new_template.id)
    db_session.commit()
    db_session.refresh(old_template)
    assert replacement.mapping_config["replaces_mapping_id"] == str(old_template.id)
    assert replacement.mapping_config[TEMPLATE_MAPPING_ID_KEY] == str(new_template.id)
    assert old_template.status == "superseded"
    # The contract table is no prediction of this video, so its template is not replaced.
    db_session.refresh(new_template)
    assert new_template.status == "active"

    # A recorded mapping from the new template is the next rerun's predecessor.
    again = _succeeded_run(admin_client, db_session, world, upgraded_predictions())
    again_mapping = ensure_prediction_mapping(db_session, run=again, template_id=new_template.id)
    db_session.commit()
    assert again_mapping.mapping_config["replaces_mapping_id"] == str(replacement.id)


def test_another_model_scoring_the_same_video_does_not_take_over_its_entities(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    first_table = _predictions(db_session, project, "g1")
    template = _template(db_session, project, first_table)
    _succeeded_run(admin_client, db_session, world, first_table)

    # A second model's run on the same video (the fixture allows one model world per project).
    other_model = create_video_model(admin_client, project, name=f"Other {uuid.uuid4().hex[:6]}")
    other_run = _succeeded_run(
        admin_client, db_session, world, _predictions(db_session, project, "g1")
    )
    other_run.model_id = uuid.UUID(other_model["id"])
    db_session.add(other_run)
    db_session.commit()
    mapping = ensure_prediction_mapping(db_session, run=other_run, template_id=template.id)
    db_session.commit()
    db_session.refresh(template)
    assert "replaces_mapping_id" not in mapping.mapping_config
    assert template.status == "active"


def test_a_template_that_does_not_fit_the_table_fails_with_the_reason(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    template = _template(db_session, project, _predictions(db_session, project, "g1"))
    wrong = ingest(
        db_session,
        project,
        pd.DataFrame({"other": ["x"]}),
        f"predictions_{uuid.uuid4().hex[:6]}",
    )
    run = _succeeded_run(admin_client, db_session, world, wrong)
    with pytest.raises(PredictionMappingError, match="does not fit"):
        ensure_prediction_mapping(db_session, run=run, template_id=template.id)


def test_a_template_from_another_project_is_refused(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    run = _succeeded_run(admin_client, db_session, world, _predictions(db_session, project, "g1"))
    with pytest.raises(PredictionMappingError, match="not a mapping in this project"):
        ensure_prediction_mapping(db_session, run=run, template_id=uuid.uuid4())
