"""The catalog sync's write rules against a real database.

Provider lists are injected (no network). Public catalogs are served empty
through the httpx mock unless a test gives them content.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
import respx
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.core.llm.catalog_sync as catalog_sync
from backend.config import settings
from backend.core.llm.catalog_sync import (
    CatalogSyncIncomplete,
    raise_if_incomplete,
    sync_model_catalog,
)
from backend.core.llm.provider_listing_parse import ListedModel
from backend.core.ops.scheduled_tasks.cancellation import ScheduledTaskCancelled
from backend.models.audit.logs import AuditLog
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride
from backend.models.tenants.tenants import Tenant
from backend.models.usage.token_usage import TokenUsage
from backend.tests.api.modeling.admin_model_catalog_helpers import mock_catalogs

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _listable(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Only the providers a test names hold platform credentials."""
    configured: set[str] = {"openai", "openrouter"}
    monkeypatch.setattr(catalog_sync, "provider_listable", lambda name: name in configured)
    monkeypatch.setattr(settings, "agent_model", "")
    monkeypatch.setattr(settings, "openai_embedding_model", "")
    monkeypatch.setattr(settings, "default_tenant_ai_funding", None)
    return configured


@pytest.fixture(autouse=True)
def _empty_catalogs(mock_httpx: respx.MockRouter) -> None:
    mock_catalogs(mock_httpx, ai_directory={})


def _row(session: Session, provider: str, model_id: str, **fields: object) -> LLMModel:
    values = {"display_name": model_id, "source": "fetched", "enabled": True, **fields}
    row = LLMModel(provider=provider, model_id=model_id, **values)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _lists(**listings: list[ListedModel]):
    def list_models(provider: str) -> list[ListedModel]:
        if provider not in listings:
            raise RuntimeError(f"{provider} is unreachable")
        return listings[provider]

    return list_models


def _get(session: Session, provider: str, model_id: str) -> LLMModel:
    session.expire_all()
    row = session.exec(
        select(LLMModel).where(LLMModel.provider == provider, LLMModel.model_id == model_id)
    ).one()
    return row


CHAT = ListedModel(model_id="gpt-6.2-sol", mode="chat")
OPENROUTER_PRICED = ListedModel(
    model_id="openai/gpt-6.3-astra",
    mode="chat",
    display_name="OpenAI: GPT-6.3 Astra",
    context_window=1050000,
    input_price_per_1m=8.0,
    output_price_per_1m=40.0,
    supports_tools=True,
)


class TestAddingModels:
    def test_new_chat_model_is_added_without_inventing_a_price(self, db_session: Session):
        unpriced = ListedModel(model_id="gpt-7.0-unpriced", mode="chat")
        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[unpriced], openrouter=[OPENROUTER_PRICED]),
        )

        added = _get(db_session, "openai", "gpt-7.0-unpriced")
        assert added.enabled is True
        assert added.supports_tools is True
        assert added.client_type == "responses_websocket"
        assert added.input_price_per_1m is None
        assert added.output_price_per_1m is None
        assert "openai:gpt-7.0-unpriced" in result["added"]
        assert "openai:gpt-7.0-unpriced" in result["pricing_needed"]

    def test_azure_deployment_inherits_official_azure_pricing_via_base_model(
        self,
        db_session: Session,
        mock_httpx: respx.MockRouter,
        _listable: set[str],
    ):
        _listable.add("azure_openai")
        mock_catalogs(
            mock_httpx,
            models_dev={
                "azure": {
                    "models": {
                        "gpt-6.2-sol": {
                            "id": "gpt-6.2-sol",
                            "name": "GPT-6.2 Sol",
                            "tool_call": True,
                            "reasoning": True,
                            "cost": {
                                "input": 2.0,
                                "output": 10.0,
                                "cache_read": 0.1,
                                "tiers": [
                                    {
                                        "input": 4.0,
                                        "output": 15.0,
                                        "tier": {"type": "context", "size": 272_000},
                                    }
                                ],
                            },
                            "limit": {"context": 1_050_000},
                            "modalities": {"input": ["text", "image"], "output": ["text"]},
                        },
                        "deepseek-v4-flash": {
                            "id": "deepseek-v4-flash",
                            "name": "DeepSeek V4 Flash",
                            "tool_call": True,
                            "reasoning": True,
                            "cost": {"input": 0.19, "output": 0.51, "cache_read": 0.028},
                            "limit": {"context": 1_048_576},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        },
                    }
                }
            },
        )
        azure_sol = ListedModel(
            model_id="prod-sol-deployment", mode="chat", base_model="gpt-6.2-sol"
        )
        azure_deepseek = ListedModel(
            model_id="DeepSeek-V4-Flash", mode="chat", base_model="DeepSeek-V4-Flash"
        )

        result = sync_model_catalog(
            db_session,
            list_models=_lists(
                openai=[CHAT],
                openrouter=[OPENROUTER_PRICED],
                azure_openai=[azure_sol, azure_deepseek],
            ),
        )

        row = _get(db_session, "azure_openai", "prod-sol-deployment")
        assert row.display_name == "GPT-6.2 Sol (Azure)"
        # Capped to the 272K short-context tier threshold to match base rates.
        assert row.context_window == 272_000
        assert (row.input_price_per_1m, row.output_price_per_1m) == (2.0, 10.0)
        assert row.cached_input_price_per_1m == pytest.approx(0.1)
        assert row.supports_tools is True
        assert row.supports_vision is True
        assert row.supports_reasoning is True
        assert row.client_type == "responses_websocket"
        assert "azure_openai:prod-sol-deployment" not in result["pricing_needed"]

        # Mixed-case non-OpenAI Azure AI Services deployment matches case-insensitively
        # and stays on openai_compat rather than OpenAI Responses transport.
        ds = _get(db_session, "azure_openai", "DeepSeek-V4-Flash")
        assert ds.display_name == "DeepSeek V4 Flash (Azure)"
        assert ds.context_window == 1_048_576
        assert (ds.input_price_per_1m, ds.output_price_per_1m) == (0.19, 0.51)
        assert ds.cached_input_price_per_1m == pytest.approx(0.028)
        assert ds.client_type == "openai_compat"
        assert "azure_openai:DeepSeek-V4-Flash" not in result["pricing_needed"]

    def test_provider_published_prices_are_used(self, db_session: Session):
        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        row = _get(db_session, "openrouter", "openai/gpt-6.3-astra")
        assert (row.input_price_per_1m, row.output_price_per_1m) == (8.0, 40.0)
        assert row.context_window == 1050000
        assert row.supports_tools is True
        assert "openrouter:openai/gpt-6.3-astra" not in result["pricing_needed"]

    def test_non_chat_and_unoffered_models_are_not_added(self, db_session: Session):
        sync_model_catalog(
            db_session,
            list_models=_lists(
                openai=[
                    CHAT,
                    ListedModel(model_id="tts-1", mode=""),
                    ListedModel(model_id="gpt-5-hidden", mode="chat", offered=False),
                ],
                openrouter=[OPENROUTER_PRICED],
            ),
        )

        ids = set(db_session.exec(select(LLMModel.model_id)).all())
        assert "tts-1" not in ids
        assert "gpt-5-hidden" not in ids

    def test_a_catalog_cannot_add_a_model_the_provider_does_not_list(
        self, db_session: Session, mock_httpx: respx.MockRouter
    ):
        mock_catalogs(
            mock_httpx,
            ai_directory={
                "openai": {
                    "models": {
                        "gpt-6.2-sol": {
                            "id": "gpt-6.2-sol",
                            "name": "GPT-6.2 Sol",
                            "features": {"tool_call": True},
                            "pricing": {"input": 2.0, "output": 12.0},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        },
                        "gpt-ghost": {
                            "id": "gpt-ghost",
                            "name": "Ghost",
                            "pricing": {"input": 1.0, "output": 1.0},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        },
                    }
                }
            },
        )

        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        ids = set(db_session.exec(select(LLMModel.model_id)).all())
        assert "gpt-ghost" not in ids
        priced = _get(db_session, "openai", "gpt-6.2-sol")
        assert (priced.input_price_per_1m, priced.output_price_per_1m) == (2.0, 12.0)
        assert priced.supports_tools is True
        assert "openai:gpt-6.2-sol" not in result["pricing_needed"]

    def test_a_catalog_still_prices_a_kept_model_the_provider_stopped_listing(
        self, db_session: Session, mock_httpx: respx.MockRouter
    ):
        _row(db_session, "openai", "gpt-legacy")
        mock_catalogs(
            mock_httpx,
            ai_directory={
                "openai": {
                    "models": {
                        "gpt-legacy": {
                            "id": "gpt-legacy",
                            "name": "GPT Legacy",
                            "pricing": {"input": 3.0, "output": 9.0},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        },
                    }
                }
            },
        )

        sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        legacy = _get(db_session, "openai", "gpt-legacy")
        assert legacy.enabled is False
        assert (legacy.input_price_per_1m, legacy.output_price_per_1m) == (3.0, 9.0)


class TestRetiringModels:
    def test_unlisted_model_is_disabled_never_deleted(self, db_session: Session):
        stale = _row(db_session, "openrouter", "anthropic/claude-3-5-sonnet")
        db_session.add(TokenUsage(provider="openrouter", model_id="anthropic/claude-3-5-sonnet"))
        db_session.commit()

        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        row = _get(db_session, "openrouter", "anthropic/claude-3-5-sonnet")
        assert row.id == stale.id
        assert row.enabled is False
        assert row.retired_at is not None
        assert "openrouter:anthropic/claude-3-5-sonnet" in result["retired"]
        usage = db_session.exec(
            select(TokenUsage).where(TokenUsage.model_id == "anthropic/claude-3-5-sonnet")
        ).one()
        assert usage.provider == "openrouter"

    def test_a_model_in_a_tenant_funding_policy_is_never_disabled(self, db_session: Session):
        _row(db_session, "openai", "gpt-4o-pinned")
        db_session.add(
            Tenant(
                name="Funded",
                slug="funded-catalog",
                settings_json={
                    "ai_funding": {
                        "included_monthly_usd": 10,
                        "included_models": [{"provider": "openai", "model": "gpt-4o-pinned"}],
                        "agent_model": {"provider": "openai", "model": "gpt-4o-pinned"},
                    }
                },
            )
        )
        db_session.commit()

        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        row = _get(db_session, "openai", "gpt-4o-pinned")
        assert row.enabled is True
        assert row.retired_at is None
        assert result["pinned_unlisted"] == ["openai:gpt-4o-pinned"]
        assert "openai:gpt-4o-pinned" not in result["retired"]

    def test_a_tenant_agent_model_override_is_never_disabled(self, db_session: Session):
        _row(db_session, "openrouter", "mistralai/mistral-large")
        tenant = Tenant(name="Override", slug="override-catalog")
        db_session.add(tenant)
        db_session.flush()
        db_session.add(
            TenantConfigOverride(
                tenant_id=tenant.id,
                key="agent_model",
                value="openrouter:mistralai/mistral-large",
                is_secret=False,
                updated_by="test",
            )
        )
        db_session.commit()

        sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        assert _get(db_session, "openrouter", "mistralai/mistral-large").enabled is True

    def test_the_platform_agent_model_is_never_disabled(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ):
        _row(db_session, "openai", "gpt-4o-platform")
        monkeypatch.setattr(settings, "agent_model", "openai:gpt-4o-platform")

        sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        assert _get(db_session, "openai", "gpt-4o-platform").enabled is True

    def test_the_platform_default_codex_agent_is_never_disabled(
        self, db_session: Session, _listable: set[str]
    ):
        _listable.add("chatgpt_codex")
        _row(db_session, "chatgpt_codex", "gpt-6.3-astra", supports_tools=True)
        _row(db_session, "chatgpt_codex", "gpt-5.4", supports_tools=True)
        codex_list = [ListedModel(model_id="gpt-6.2-sol", mode="chat", supports_tools=True)]

        result = sync_model_catalog(
            db_session,
            list_models=_lists(
                openai=[CHAT], openrouter=[OPENROUTER_PRICED], chatgpt_codex=codex_list
            ),
        )

        assert _get(db_session, "chatgpt_codex", "gpt-6.3-astra").enabled is True
        assert _get(db_session, "chatgpt_codex", "gpt-5.4").enabled is False
        assert "chatgpt_codex:gpt-6.3-astra" in result["pinned_unlisted"]

    def test_an_empty_list_retires_nothing_and_fails_the_provider(self, db_session: Session):
        _row(db_session, "openai", "gpt-4o")

        result = sync_model_catalog(
            db_session, list_models=_lists(openai=[], openrouter=[OPENROUTER_PRICED])
        )

        assert _get(db_session, "openai", "gpt-4o").enabled is True
        assert result["providers"]["openai"]["status"] == "failed"

    def test_providers_without_platform_credentials_are_left_alone(self, db_session: Session):
        _row(db_session, "minimax", "MiniMax-M1")

        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        assert _get(db_session, "minimax", "MiniMax-M1").enabled is True
        assert result["providers"]["minimax"] == {"status": "not_configured"}


class TestFailureIsolation:
    def test_one_provider_failing_does_not_stop_the_others(self, db_session: Session):
        _row(db_session, "openai", "gpt-4o")
        _row(db_session, "openrouter", "anthropic/claude-3-5-haiku")

        result = sync_model_catalog(db_session, list_models=_lists(openrouter=[OPENROUTER_PRICED]))

        assert result["providers"]["openai"]["status"] == "failed"
        assert "unreachable" in result["providers"]["openai"]["error"]
        assert _get(db_session, "openai", "gpt-4o").enabled is True
        assert _get(db_session, "openrouter", "anthropic/claude-3-5-haiku").enabled is False
        with pytest.raises(CatalogSyncIncomplete, match="openai"):
            raise_if_incomplete(result)


class TestRelisting:
    def test_a_model_offered_again_is_re_enabled(self, db_session: Session):
        _row(
            db_session,
            "openai",
            "gpt-6.2-sol",
            enabled=False,
            retired_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
        )

        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        row = _get(db_session, "openai", "gpt-6.2-sol")
        assert row.enabled is True
        assert row.retired_at is None
        assert result["relisted"] == ["openai:gpt-6.2-sol"]

    def test_an_operator_disabled_model_stays_disabled(self, db_session: Session):
        _row(db_session, "openai", "gpt-6.2-sol", enabled=False)
        _row(db_session, "openai", "gpt-old-off", enabled=False)

        result = sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        assert _get(db_session, "openai", "gpt-6.2-sol").enabled is False
        assert _get(db_session, "openai", "gpt-old-off").retired_at is None
        assert result["relisted"] == []

    def test_manual_rows_keep_their_values(self, db_session: Session):
        _row(
            db_session,
            "openrouter",
            "openai/gpt-6.3-astra",
            source="manual",
            input_price_per_1m=7.0,
            output_price_per_1m=35.0,
        )

        sync_model_catalog(
            db_session,
            list_models=_lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED]),
        )

        row = _get(db_session, "openrouter", "openai/gpt-6.3-astra")
        assert (row.input_price_per_1m, row.output_price_per_1m) == (7.0, 35.0)


class TestScheduledRunAndAdminView:
    def test_the_run_records_its_change_report_for_the_admin_view(
        self,
        db_session: Session,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.core.ops.tasks.system import llm_refresh

        _row(db_session, "openrouter", "google/gemini-2.0-flash-exp")
        unpriced = ListedModel(model_id="gpt-7.0-unpriced", mode="chat")
        listing = _lists(openai=[unpriced], openrouter=[OPENROUTER_PRICED])
        monkeypatch.setattr(
            llm_refresh,
            "sync_model_catalog",
            lambda session, progress: sync_model_catalog(session, list_models=listing),
        )

        llm_refresh.run_scheduled_model_catalog_sync(db_session)
        response = admin_client.get("/api/admin/models/sync")

        assert response.status_code == 200
        body = response.json()
        assert body["task"]["task_name"] == "llm_models_sync_daily"
        assert body["last_result"]["problems"] == []
        assert "openrouter:google/gemini-2.0-flash-exp" in body["last_result"]["retired"]
        assert "openai:gpt-7.0-unpriced" in body["last_result"]["pricing_needed"]
        event = db_session.exec(
            select(AuditLog).where(AuditLog.event_type == "llm_models.sync")
        ).one()
        assert event.outcome == "success"

    def test_a_failed_provider_fails_the_run_after_recording_it(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.core.ops.tasks.system import llm_refresh

        listing = _lists(openrouter=[OPENROUTER_PRICED])
        monkeypatch.setattr(
            llm_refresh,
            "sync_model_catalog",
            lambda session, progress: sync_model_catalog(session, list_models=listing),
        )

        with pytest.raises(CatalogSyncIncomplete):
            llm_refresh.run_scheduled_model_catalog_sync(db_session)

        event = db_session.exec(
            select(AuditLog).where(AuditLog.event_type == "llm_models.sync")
        ).one()
        assert event.outcome == "failure"
        assert event.details["providers"]["openai"]["status"] == "failed"
        assert event.details["problems"] == ["openai: RuntimeError: openai is unreachable"]

    def test_an_operator_cancel_stops_the_sync_at_its_next_progress_report(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.core.ops.tasks.system import llm_refresh

        db_session.add(
            ScheduledTaskState(
                task_name=llm_refresh.MODEL_CATALOG_SYNC_TASK,
                last_status="cancelling",
                cancel_requested_at=datetime.now(timezone.utc),
            )
        )
        db_session.commit()
        listing = _lists(openai=[CHAT], openrouter=[OPENROUTER_PRICED])
        monkeypatch.setattr(
            llm_refresh,
            "sync_model_catalog",
            lambda session, progress: sync_model_catalog(
                session, list_models=listing, progress=progress
            ),
        )

        with pytest.raises(ScheduledTaskCancelled):
            llm_refresh.run_scheduled_model_catalog_sync(db_session)

        assert "gpt-6.2-sol" not in set(db_session.exec(select(LLMModel.model_id)).all())

    def test_the_admin_model_list_flags_pricing_needed(
        self, db_session: Session, admin_client: TestClient
    ):
        _row(db_session, "openai", "gpt-unpriced")
        _row(db_session, "openai", "gpt-priced", input_price_per_1m=1.0, output_price_per_1m=2.0)

        rows = {row["model_id"]: row for row in admin_client.get("/api/admin/models").json()}

        assert rows["gpt-unpriced"]["pricing_needed"] is True
        assert rows["gpt-priced"]["pricing_needed"] is False
