"""Admission of video events runs: video and context inputs on a self-hosted profile."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.tests.integration.modeling.test_modeling_capacity import _profile
from backend.tests.support.model_runner_fixtures import (
    VIDEO_BYTES,
    bundle_bytes,
    register,
    upload_file,
    video_world,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _no_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.api.modeling.routes.dispatch_model_run", lambda *_a, **_k: None)


def _run(client: TestClient, model_id: str, body: dict):
    return client.post(f"/api/models/{model_id}/runs", json=body)


def test_video_and_context_inputs_are_admitted_with_exact_identities(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)

    response = _run(admin_client, world.model["id"], world.run_body())

    assert response.status_code == 202, response.text
    run = db_session.get(ModelRun, uuid.UUID(response.json()["id"]))
    assert run is not None
    assert run.provider == "self_hosted"
    assert run.status == "queued"
    file_asset = db_session.get(FileAsset, uuid.UUID(world.video_file_id))
    assert file_asset is not None
    video, context = run.input_bindings
    assert video == {
        "role": "prediction",
        "kind": "video",
        "video_id": str(world.video.id),
        "file_id": world.video_file_id,
        "storage_reference": file_asset.blob_key,
        "content_sha256": file_asset.content_hash,
        "size_bytes": len(VIDEO_BYTES),
        "content_type": "video/mp4",
        "filename": "game.mp4",
        "display_name": "Game 1",
        "duration_seconds": 5400.0,
        "width": None,
        "height": None,
    }
    assert context["kind"] == "datatable"
    assert context["role"] == "context"
    assert context["table_id"] == str(world.context.id)
    assert context["row_count"] == 2
    assert run.run_spec["inputs"] == run.input_bindings
    assert run.run_spec["compute"]["environment_id"] == "runner-label:gpu-5090"
    assert run.run_spec["parameters"] == {"confidence_floor": "strict"}


def test_context_is_optional(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)

    response = _run(admin_client, world.model["id"], world.run_body(context=False))

    assert response.status_code == 202, response.text


def test_video_models_only_run_on_self_hosted_profiles(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    azure = _profile(tenant_id=project.tenant_id, actor_id=admin_user.id, name="azure-cpu")
    db_session.add(azure)
    db_session.commit()
    world.policy.allowed_profile_ids = [*world.policy.allowed_profile_ids, str(azure.id)]
    world.policy.allowed_regions = ["self-hosted", "eastus"]
    db_session.add(world.policy)
    db_session.commit()

    response = _run(
        admin_client, world.model["id"], world.run_body(compute_profile_id=str(azure.id))
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "self_hosted_runner_required"


def test_inputs_must_match_the_bundle_declaration(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    table_as_prediction = world.run_body(
        inputs=[
            {
                "role": "prediction",
                "table_id": str(world.context.id),
                "transaction_id": str(world.context.live_transaction_id),
            }
        ]
    )

    mismatch = _run(admin_client, world.model["id"], table_as_prediction)

    assert mismatch.status_code == 422
    assert mismatch.json()["detail"]["code"] == "input_kind_mismatch"


def test_context_is_refused_when_the_bundle_does_not_declare_it(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    manifest = {
        "schema_version": 1,
        "entrypoint": ["python", "-m", "possessions"],
        "inputs": {"prediction": "video"},
        "outputs": {"predictions": {"format": "parquet"}},
    }
    file_id = upload_file(
        admin_client, project, "v2.tar.gz", bundle_bytes(manifest), "application/gzip"
    )
    version = register(admin_client, world.model["id"], file_id).json()
    admin_client.post(
        f"/api/models/{world.model['id']}/versions/{version['id']}/approve",
        json={"note": "prediction-only bundle"},
    )

    response = _run(
        admin_client, world.model["id"], world.run_body(source_model_version_id=version["id"])
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "input_not_declared"


def test_candidate_versions_cannot_run(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    file_id = upload_file(
        admin_client, project, "v3.tar.gz", bundle_bytes(extra=b"#3"), "application/gzip"
    )
    candidate = register(admin_client, world.model["id"], file_id).json()

    response = _run(
        admin_client, world.model["id"], world.run_body(source_model_version_id=candidate["id"])
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "model_version_not_approved"


def test_only_batch_prediction_applies_to_video_models(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    body = world.run_body(
        run_kind="evaluate",
        inputs=[
            {
                "role": "evaluation",
                "table_id": str(world.context.id),
                "transaction_id": str(world.context.live_transaction_id),
            }
        ],
    )

    response = _run(admin_client, world.model["id"], body)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "run_kind_unsupported"


def test_unknown_archived_or_foreign_videos_are_not_disclosed(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    unknown = world.run_body()
    unknown["inputs"][0]["video_id"] = str(uuid.uuid4())

    assert _run(admin_client, world.model["id"], unknown).status_code == 404
    world.video.archived_at = world.video.created_at
    db_session.add(world.video)
    db_session.commit()
    assert _run(admin_client, world.model["id"], world.run_body()).status_code == 404
