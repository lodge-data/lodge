"""Tests for LLM model registry CRUD endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.pipelines.llm_models import LLMModel

pytestmark = pytest.mark.integration


class TestModelCRUD:
    def test_list_empty(self, admin_client: TestClient):
        response = admin_client.get("/api/admin/models")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_custom_model(self, admin_client: TestClient):
        response = admin_client.post(
            "/api/admin/models",
            json={
                "provider": "custom",
                "model_id": "my-tuned-llama",
                "display_name": "My Llama",
                "context_window": 32000,
                "input_price_per_1m": 0.5,
                "output_price_per_1m": 1.0,
                "supports_tools": True,
                "supports_embedding": False,
                "supports_vision": True,
                "supports_reasoning": True,
                "client_type": "native",
            },
        )
        assert response.status_code == 201
        body = response.json()
        assert body["provider"] == "custom"
        assert body["source"] == "manual"
        assert body["supports_vision"] is True
        assert body["supports_reasoning"] is True
        assert body["client_type"] == "native"

    def test_create_with_unknown_provider_rejected(self, admin_client: TestClient):
        response = admin_client.post(
            "/api/admin/models",
            json={
                "provider": "not-a-real-provider",
                "model_id": "foo",
                "display_name": "Foo",
            },
        )
        assert response.status_code == 400

    def test_duplicate_create_conflicts(self, admin_client: TestClient):
        body = {
            "provider": "custom",
            "model_id": "dup-id",
            "display_name": "Dup",
        }
        first = admin_client.post("/api/admin/models", json=body)
        assert first.status_code == 201

        second = admin_client.post("/api/admin/models", json=body)
        assert second.status_code == 409

    def test_patch_enabled_only_does_not_promote_to_manual(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        model = LLMModel(
            provider="openai",
            model_id="gpt-4o",
            display_name="GPT-4o",
            source="fetched",
            enabled=True,
        )
        db_session.add(model)
        db_session.commit()
        db_session.refresh(model)

        response = admin_client.patch(
            f"/api/admin/models/{model.id}",
            json={"enabled": False},
        )
        assert response.status_code == 200
        db_session.refresh(model)
        assert model.source == "fetched"
        assert model.enabled is False

    def test_patch_content_field_promotes_to_manual(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        model = LLMModel(
            provider="openai",
            model_id="gpt-4o",
            display_name="GPT-4o",
            source="fetched",
            input_price_per_1m=2.50,
            enabled=True,
        )
        db_session.add(model)
        db_session.commit()
        db_session.refresh(model)

        response = admin_client.patch(
            f"/api/admin/models/{model.id}",
            json={"input_price_per_1m": 1.99, "supports_reasoning": True},
        )
        assert response.status_code == 200
        db_session.refresh(model)
        assert model.source == "manual"
        assert model.supports_reasoning is True
