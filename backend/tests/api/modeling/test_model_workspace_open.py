from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _model(
    db_session: Session,
    project: Project,
    admin_user: User,
    *,
    name: str = "Customer churn",
) -> ModelAsset:
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        description="Governed model workspace integration test",
        task_type="classification",
        target_column="churned",
        input_schema={"columns": [{"name": "tenure_months", "type": "integer"}]},
        output_schema={"columns": [{"name": "prediction", "type": "string"}]},
        training_spec={},
        release_policy={},
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )
    db_session.add(model)
    db_session.commit()
    db_session.refresh(model)
    return model


def test_model_detail_is_a_normal_asset_and_does_not_require_compute_policy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    model = _model(db_session, project, admin_user)

    response = admin_client.get(f"/api/models/{model.id}")

    assert response.status_code == 200, response.text
    assert response.json()["name"] == model.name


def test_model_asset_id_is_rejected_as_a_conversation_workspace_kind(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    model = _model(db_session, project, admin_user)
    response = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "model",
            "workspace_id": str(model.id),
            "mode": "build",
        },
    )
    assert response.status_code == 422, response.text


def test_project_singleton_model_workspace_opens_as_a_named_tab_and_snapshots(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Model workspace chat",
    )
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(conversation)

    opened = admin_client.post(
        f"/api/research/conversations/{conversation.id}/tabs",
        json={
            "workspace_kind": "model_studio",
            "workspace_id": str(project.id),
        },
    )

    assert opened.status_code == 201, opened.text
    tab = opened.json()["tabs"][0]
    assert tab["workspace_kind"] == "model_studio"
    assert tab["workspace_id"] == str(project.id)
    assert tab["workspace_name"] == "Models"

    snapshot = admin_client.post(
        "/api/workspace-snapshots",
        json={
            "workspace_kind": "model_studio",
            "workspace_id": str(project.id),
            "state": {
                "workspace_id": str(project.id),
                "selected_model_id": None,
                "creating": True,
            },
            "conversation_id": str(conversation.id),
        },
    )
    assert snapshot.status_code == 201, snapshot.text


def test_project_singleton_model_workspace_cannot_cross_conversation_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Model workspace isolation",
    )
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other model project",
        description="Cross-project model workspace probe",
        owner_id=admin_user.id,
    )
    db_session.add(conversation)
    db_session.add(other_project)
    db_session.commit()
    db_session.refresh(conversation)

    response = admin_client.post(
        f"/api/research/conversations/{conversation.id}/tabs",
        json={
            "workspace_kind": "model_studio",
            "workspace_id": str(other_project.id),
        },
    )

    assert response.status_code == 404


def test_model_card_revision_captures_governed_evidence(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    model = _model(db_session, project, admin_user, name="Card model")
    initial = admin_client.get(f"/api/models/{model.id}/model-card")
    assert initial.status_code == 200, initial.text
    assert initial.json()["id"] is None

    created = admin_client.post(
        f"/api/models/{model.id}/model-cards",
        json={
            "review_status": "in_review",
            "risk_rating": "high",
            "summary": "Predicts customer churn for retention review.",
            "intended_uses": ["Prioritize manual retention review"],
            "out_of_scope_uses": ["Automatic account closure"],
            "limitations": ["Requires current tenure data"],
            "ethical_considerations": ["Monitor demographic performance slices"],
            "owners": ["Retention analytics"],
            "tags": ["retention"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["revision"] == 1
    assert body["evidence_snapshot"]["model"]["id"] == str(model.id)
    assert body["evidence_snapshot"]["runs"] == []
    assert body["hf_metadata"]["pipeline_tag"] == "tabular-classification"
    assert body["readme_markdown"].startswith("---\n")
    assert "## Model Details" in body["readme_markdown"]
    assert "## Bias, Risks, and Limitations" in body["readme_markdown"]

    history = admin_client.get(f"/api/models/{model.id}/model-cards")
    assert history.status_code == 200, history.text
    assert [row["revision"] for row in history.json()] == [1]


def test_model_configuration_update_is_versioned(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    model = _model(db_session, project, admin_user)
    previous_version = model.config_version
    response = admin_client.patch(
        f"/api/models/{model.id}",
        json={"training_spec": {"mode": "no_code", "algorithm": "auto"}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["config_version"] == previous_version + 1
    assert response.json()["training_spec"]["mode"] == "no_code"
