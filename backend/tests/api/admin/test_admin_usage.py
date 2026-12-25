from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.pipelines.llm_models import LLMModel
from backend.models.usage.token_usage import TokenUsage

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("qualified", [False, True])
def test_admin_usage_returns_model_cost_and_limit_breakdown(
    qualified: bool,
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat_model = LLMModel(
        provider="openai",
        model_id="usage-chat-test",
        display_name="Usage Chat Test",
        input_price_per_1m=2.0,
        output_price_per_1m=8.0,
        supports_tools=True,
    )
    embedding_model = LLMModel(
        provider="openai",
        model_id="usage-embedding-test",
        display_name="Usage Embedding Test",
        input_price_per_1m=0.1,
        output_price_per_1m=0.0,
        supports_embedding=True,
    )
    if qualified:
        db_session.add(
            LLMModel(
                provider="chatgpt_codex",
                model_id=chat_model.model_id,
                display_name="Subscription model",
            )
        )
    db_session.add(chat_model)
    db_session.add(embedding_model)
    db_session.add(
        TokenUsage(
            user_id=admin_user.id,
            provider="openai",
            model_id=chat_model.model_id,
            input_tokens=1_000_000,
            output_tokens=500_000,
            input_cost_usd=2.0,
            output_cost_usd=4.0,
            total_cost_usd=6.0,
        )
    )
    db_session.add(
        TokenUsage(
            user_id=None,
            provider="openai",
            model_id=embedding_model.model_id,
            input_tokens=2_000_000,
            output_tokens=0,
            input_cost_usd=0.2,
            output_cost_usd=0.0,
            total_cost_usd=0.2,
        )
    )
    db_session.commit()
    monkeypatch.setattr(
        "backend.api.admin.operations.usage.settings.agent_model",
        f"openai:{chat_model.model_id}" if qualified else chat_model.model_id,
    )
    monkeypatch.setattr(
        "backend.api.admin.operations.usage.settings.openai_embedding_model",
        embedding_model.model_id,
    )
    monkeypatch.setattr(
        "backend.api.admin.operations.usage.settings.max_monthly_cost_usd_per_user",
        10.0,
    )

    response = admin_client.get("/api/admin/usage")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["totals"]["total_cost_usd"] == pytest.approx(6.2)
    assert body["totals"]["chat_cost_usd"] == pytest.approx(6.0)
    assert body["totals"]["embedding_cost_usd"] == pytest.approx(0.2)
    assert body["totals"]["embedding_tokens"] == 2_000_000
    assert body["active_models"][0]["model_id"] == chat_model.model_id
    assert body["active_models"][0]["provider"] == "openai"
    assert body["active_models"][0]["input_price_per_1m"] == 2.0
    assert body["active_models"][1]["model_id"] == embedding_model.model_id
    assert body["users"][0]["percent_of_monthly_cap"] == pytest.approx(60.0)
    model_rows = {row["model_id"]: row for row in body["models"]}
    assert model_rows[embedding_model.model_id]["supports_embedding"] is True
