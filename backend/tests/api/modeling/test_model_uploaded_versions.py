"""Video events models: register an uploaded code bundle, then approve it with a note."""

from __future__ import annotations

import hashlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.audit.logs import AuditLog
from backend.models.events.domain_events import DomainEvent
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.tests.conftest import _token_for
from backend.tests.support.model_runner_fixtures import (
    MANIFEST,
    bundle_bytes,
    create_video_model,
    register,
    upload_file,
)

pytestmark = pytest.mark.integration


def test_video_events_model_has_no_target_column(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    body = create_video_model(admin_client, project)

    assert body["task_type"] == "video_events"
    assert body["target_column"] is None
    model = db_session.get(ModelAsset, uuid.UUID(body["id"]))
    assert model is not None and model.input_schema == {"inputs": {"prediction": "video"}}


def test_uploaded_bundle_registers_an_immutable_candidate_version(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    data = bundle_bytes()
    file_id = upload_file(admin_client, project, "possessions.tar.gz", data, "application/gzip")

    response = register(admin_client, model["id"], file_id)

    assert response.status_code == 201, response.text
    body = response.json()
    sha256 = hashlib.sha256(data).hexdigest()
    assert body["state"] == "candidate"
    assert body["source_kind"] == "uploaded_artifact"
    assert body["version"] == 1
    assert body["artifact_sha256"] == sha256
    assert body["artifact_size_bytes"] == len(data)
    assert body["environment_lock_sha256"] is None
    assert body["input_schema"] == {"inputs": MANIFEST["inputs"], "run_kinds": ["batch_predict"]}
    assert body["training_summary"]["bundle"]["entrypoint"] == MANIFEST["entrypoint"]
    assert body["training_summary"]["bundle"]["source_file_id"] == file_id
    version = db_session.get(ModelVersion, uuid.UUID(body["id"]))
    assert version is not None
    assert version.artifact_key == f"models/{model['id']}/artifacts/{sha256}.tar.gz"
    with project_storage_scope(project.tenant_id, project.id):
        assert get_object_storage().get(version.artifact_key) == data
        assert json.loads(get_object_storage().get(version.manifest_key)) == MANIFEST
    edge = db_session.exec(
        select(AssetEdge).where(
            AssetEdge.upstream_id == uuid.UUID(file_id),
            AssetEdge.downstream_id == uuid.UUID(model["id"]),
        )
    ).one()
    assert edge.edge_type == "derived_from"
    assert db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "model.version.registered")
    ).first()

    duplicate = register(admin_client, model["id"], file_id)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "bundle_already_registered"

    second = register(
        admin_client,
        model["id"],
        upload_file(
            admin_client, project, "v2.tar.gz", bundle_bytes(extra=b"# v2"), "application/gzip"
        ),
    )
    assert second.status_code == 201, second.text
    assert second.json()["version"] == 2


@pytest.mark.parametrize(
    ("filename", "data", "code"),
    [
        ("possessions.tar.gz", bundle_bytes(manifest=None), "bundle_invalid"),
        (
            "possessions.tar.gz",
            bundle_bytes(manifest={**MANIFEST, "entrypoint": ["bash", "go.sh"]}),
            "bundle_invalid",
        ),
        ("possessions.tar", bundle_bytes(), "bundle_invalid"),
        ("possessions.zip", b"not a zip", "bundle_invalid"),
    ],
)
def test_invalid_bundles_are_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    filename: str,
    data: bytes,
    code: str,
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, filename, data, "application/octet-stream")

    response = register(admin_client, model["id"], file_id)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code
    assert (
        db_session.exec(
            select(ModelVersion).where(ModelVersion.model_id == uuid.UUID(model["id"]))
        ).all()
        == []
    )


def test_bundle_size_limit(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "big.tar.gz", bundle_bytes(), "application/gzip")
    monkeypatch.setattr(settings, "model_bundle_max_bytes", 10)

    response = register(admin_client, model["id"], file_id)

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "bundle_too_large"


def test_tabular_models_do_not_take_bundles(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="tabular",
        task_type="classification",
        target_column="label",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={},
        release_policy={},
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )
    db_session.add(model)
    db_session.commit()
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")

    response = register(admin_client, str(model.id), file_id)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "uploaded_artifact_unsupported"


def test_unreadable_files_and_models_are_not_disclosed(
    admin_client: TestClient, project: Project, normal_user
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")

    assert register(admin_client, model["id"], str(uuid.uuid4())).status_code == 404
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    assert register(admin_client, model["id"], file_id).status_code == 404


def test_uploaded_bundle_is_approved_with_a_recorded_note(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    version = register(admin_client, model["id"], file_id).json()
    approve = f"/api/models/{model['id']}/versions/{version['id']}/approve"

    missing = admin_client.post(approve, json={})
    with_evaluation = admin_client.post(approve, json={"evaluation_run_id": str(uuid.uuid4())})
    approved = admin_client.post(approve, json={"note": "Checked against three labelled games"})
    again = admin_client.post(approve, json={"note": "again"})

    assert missing.status_code == 422
    assert with_evaluation.status_code == 409
    assert with_evaluation.json()["detail"]["code"] == "independent_evaluation_required"
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["state"] == "approved"
    assert body["approval_note"] == "Checked against three labelled games"
    assert body["approved_by"] == str(admin_user.id)
    assert body["approved_at"] is not None
    assert again.status_code == 409
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "model.version.approved",
            AuditLog.target_id == version["id"],
        )
    ).one()
    assert audit.details["approval_note"] == "Checked against three labelled games"
    assert audit.actor_user_id == admin_user.id
    event = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "model.version.approved")
    ).one()
    assert event.payload["approval_note"] == "Checked against three labelled games"


def test_a_registered_bundle_becomes_a_version_with_its_own_card(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    """MODEL_CARD.md becomes the version's card; the model's governance fields carry forward."""
    from backend.models.modeling.cards import ModelCardRevision
    from backend.tests.support.model_runner_fixtures import (
        CARD,
        bundle_bytes,
        create_video_model,
        register,
        upload_file,
    )

    model = create_video_model(admin_client, project, name=f"Carded {uuid.uuid4().hex[:6]}")
    first = register(
        admin_client,
        model["id"],
        upload_file(admin_client, project, "v1.tar.gz", bundle_bytes(), "application/gzip"),
    )
    assert first.status_code == 201, first.text
    card = admin_client.get(
        f"/api/models/{model['id']}/model-card", params={"model_version_id": first.json()["id"]}
    ).json()
    assert card["documentation_markdown"] == CARD.decode().strip()
    assert card["summary"] == "Finds possessions and half-court crossings in a game video."
    assert "## Technical Documentation" in card["readme_markdown"]
    assert "### How to use it" in card["readme_markdown"]

    edited = admin_client.post(
        f"/api/models/{model['id']}/model-cards",
        json={
            "model_version_id": first.json()["id"],
            "summary": "Edited",
            "limitations": ["Broadcast video only"],
            "owners": ["BIOS"],
            "documentation_markdown": CARD.decode(),
        },
    )
    assert edited.status_code in (200, 201), edited.text
    second = register(
        admin_client,
        model["id"],
        upload_file(
            admin_client, project, "v2.tar.gz", bundle_bytes(extra=b"#2"), "application/gzip"
        ),
    )
    assert second.status_code == 201, second.text
    rows = (
        db_session.query(ModelCardRevision)
        .filter(ModelCardRevision.model_version_id == uuid.UUID(second.json()["id"]))
        .all()
    )
    assert len(rows) == 1
    assert rows[0].limitations == ["Broadcast video only"] and rows[0].owners == ["BIOS"]
    assert rows[0].review_status == "draft"


def test_a_bundle_without_a_model_card_is_refused(
    admin_client: TestClient, project: Project
) -> None:
    from backend.tests.support.model_runner_fixtures import (
        bundle_bytes,
        create_video_model,
        register,
        upload_file,
    )

    model = create_video_model(admin_client, project, name=f"Uncarded {uuid.uuid4().hex[:6]}")
    response = register(
        admin_client,
        model["id"],
        upload_file(
            admin_client, project, "nocard.tar.gz", bundle_bytes(card=None), "application/gzip"
        ),
    )
    assert response.status_code == 422, response.text
    assert "MODEL_CARD.md" in response.text
