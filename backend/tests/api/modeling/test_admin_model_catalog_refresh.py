"""Tests for refreshing LLM model metadata from public catalogs."""

from __future__ import annotations

import json

import pytest
import respx
from httpx import Response
from sqlmodel import Session, select

from backend.core.llm.registry import refresh_model_catalog
from backend.models.pipelines.llm_models import LLMModel
from backend.tests.api.modeling.admin_model_catalog_helpers import (
    AI_MODEL_DIRECTORY_URL,
    LITELLM_URL,
    mock_catalogs,
)

pytestmark = pytest.mark.integration


class TestModelCatalogRefresh:
    def test_refresh_filters_non_chat_and_embedding_models(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        mock_catalogs(
            mock_httpx,
            ai_directory={
                "openai": {
                    "models": {
                        "gpt-4o": {
                            "id": "gpt-4o",
                            "name": "GPT-4o",
                            "features": {"tool_call": True},
                            "pricing": {"input": 2.5, "output": 10},
                            "limit": {"context": 128000},
                            "modalities": {"input": ["image", "text"], "output": ["text"]},
                        },
                        "tts-1": {
                            "id": "tts-1",
                            "name": "TTS 1",
                            "modalities": {"input": ["text"], "output": ["audio"]},
                        },
                        "dall-e-3": {
                            "id": "dall-e-3",
                            "name": "DALL-E 3",
                            "modalities": {"input": ["text"], "output": ["image"]},
                        },
                        "text-embedding-3-small": {
                            "id": "text-embedding-3-small",
                            "name": "text-embedding-3-small",
                            "pricing": {"input": 0.02},
                            "limit": {"context": 8191},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        },
                    }
                }
            },
        )

        counts = refresh_model_catalog(db_session)

        assert counts["inserted"] == 2
        assert counts["skipped_mode"] == 2
        assert counts["sources"] == ["ai-model-directory", "litellm"]

        rows = db_session.exec(select(LLMModel)).all()
        ids = {r.model_id for r in rows}
        assert "gpt-4o" in ids
        assert "text-embedding-3-small" in ids
        assert "tts-1" not in ids
        assert "dall-e-3" not in ids

    def test_refresh_preserves_manual_rows(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        manual = LLMModel(
            provider="openai",
            model_id="gpt-4o",
            display_name="GPT-4o",
            source="manual",
            input_price_per_1m=999.99,
            enabled=True,
        )
        db_session.add(manual)
        db_session.commit()

        mock_catalogs(
            mock_httpx,
            ai_directory={
                "openai": {
                    "models": {
                        "gpt-4o": {
                            "id": "gpt-4o",
                            "name": "GPT-4o",
                            "pricing": {"input": 2.5, "output": 10},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        }
                    }
                }
            },
        )

        counts = refresh_model_catalog(db_session)
        assert counts["skipped_manual"] == 1

        db_session.refresh(manual)
        assert manual.input_price_per_1m == 999.99

    def test_refresh_does_not_erase_seed_metadata_when_catalog_fields_are_missing(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        seeded = LLMModel(
            provider="openai",
            model_id="text-embedding-3-small",
            display_name="OpenAI text-embedding-3-small",
            source="builtin",
            context_window=8191,
            input_price_per_1m=0.02,
            output_price_per_1m=0.0,
            supports_embedding=True,
            enabled=True,
        )
        db_session.add(seeded)
        db_session.commit()

        mock_catalogs(
            mock_httpx,
            ai_directory={
                "openai": {
                    "models": {
                        "text-embedding-3-small": {
                            "id": "text-embedding-3-small",
                            "name": "text-embedding-3-small",
                            "modalities": {"input": ["text"], "output": ["text"]},
                        }
                    }
                }
            },
        )

        refresh_model_catalog(db_session)

        db_session.refresh(seeded)
        assert seeded.source == "fetched"
        assert seeded.context_window == 8191
        assert seeded.input_price_per_1m == 0.02
        assert seeded.output_price_per_1m == 0.0

    def test_refresh_applies_seed_supplements_for_missing_models(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        # Public catalogs have fallen behind. Lodge ships M2.7 in SEED_MODELS,
        # so the refresh tail supplement pass inserts it as source="builtin".
        mock_catalogs(
            mock_httpx,
            ai_directory={
                "openai": {
                    "models": {
                        "gpt-4o": {
                            "id": "gpt-4o",
                            "name": "GPT-4o",
                            "pricing": {"input": 2.5, "output": 10},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        }
                    }
                }
            },
        )

        counts = refresh_model_catalog(db_session)
        assert counts["seed_supplements"] >= 1

        query = select(LLMModel).where(
            LLMModel.provider == "minimax",
            LLMModel.model_id == "MiniMax-M2.7",
        )
        row = db_session.scalars(query).first()
        assert row is not None
        assert row.source == "builtin"

    def test_refresh_maps_gemini_catalog_to_google_ai_studio_chat_only(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        mock_catalogs(
            mock_httpx,
            ai_directory={
                "google": {
                    "models": {
                        "gemini-3.1-flash-lite": {
                            "id": "gemini-3.1-flash-lite",
                            "name": "Gemini 3.1 Flash Lite",
                            "features": {"tool_call": True},
                            "pricing": {"input": 0.25, "output": 1.5},
                            "limit": {"context": 1048576},
                            "modalities": {
                                "input": ["audio", "file", "image", "text", "video"],
                                "output": ["text"],
                            },
                        },
                        "gemini-embedding-001": {
                            "id": "gemini-embedding-001",
                            "name": "Gemini Embedding 001",
                            "pricing": {"input": 0.15},
                            "limit": {"context": 2048},
                            "modalities": {"input": ["text"], "output": ["text"]},
                        },
                    }
                }
            },
        )

        counts = refresh_model_catalog(db_session)
        assert counts["inserted"] == 1
        assert counts["skipped_mode"] == 1

        chat_query = select(LLMModel).where(
            LLMModel.provider == "google_ai_studio",
            LLMModel.model_id == "gemini-3.1-flash-lite",
        )
        chat_model = db_session.scalars(chat_query).first()
        assert chat_model is not None
        assert chat_model.source == "fetched"
        assert chat_model.supports_tools is True
        assert chat_model.supports_embedding is False

        embedding_query = select(LLMModel).where(
            LLMModel.provider == "google_ai_studio",
            LLMModel.model_id == "gemini-embedding-001",
            LLMModel.source == "fetched",
        )
        assert db_session.scalars(embedding_query).first() is None

    def test_refresh_supplement_skips_existing_rows(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        # Pre-existing manual edit for a seeded model: after refresh the
        # supplement pass must not overwrite it and must not double-insert.
        manual_m27 = LLMModel(
            provider="minimax",
            model_id="MiniMax-M2.7",
            display_name="MiniMax M2.7 (operator override)",
            source="manual",
            input_price_per_1m=0.01,
            enabled=True,
        )
        db_session.add(manual_m27)
        db_session.commit()

        mock_catalogs(mock_httpx, ai_directory={})

        refresh_model_catalog(db_session)

        query = select(LLMModel).where(
            LLMModel.provider == "minimax",
            LLMModel.model_id == "MiniMax-M2.7",
        )
        rows = db_session.scalars(query).all()
        assert len(rows) == 1
        assert rows[0].source == "manual"
        assert rows[0].input_price_per_1m == 0.01

    def test_refresh_uses_litellm_for_supported_provider_missing_from_ai_directory(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        litellm_json = {
            "MiniMax-M2.7": {
                "mode": "chat",
                "litellm_provider": "minimax",
                "input_cost_per_token": 0.0000003,
                "output_cost_per_token": 0.0000012,
                "max_input_tokens": 1000000,
                "supports_function_calling": True,
            }
        }
        mock_catalogs(mock_httpx, ai_directory={}, litellm=litellm_json)

        counts = refresh_model_catalog(db_session)
        assert counts["sources"] == ["ai-model-directory", "litellm"]

        query = select(LLMModel).where(
            LLMModel.provider == "minimax",
            LLMModel.model_id == "MiniMax-M2.7",
        )
        row = db_session.scalars(query).first()
        assert row is not None
        assert row.source == "fetched"
        assert row.input_price_per_1m == 0.30

    def test_refresh_falls_back_to_litellm_when_ai_directory_unavailable(
        self,
        mock_httpx: respx.MockRouter,
        db_session: Session,
    ):
        mock_httpx.get(AI_MODEL_DIRECTORY_URL).mock(return_value=Response(502, text="bad gateway"))
        mock_httpx.get(LITELLM_URL).mock(
            return_value=Response(
                200,
                content=json.dumps(
                    {
                        "gpt-4o-mini": {
                            "mode": "chat",
                            "litellm_provider": "openai",
                            "input_cost_per_token": 0.00000015,
                            "output_cost_per_token": 0.0000006,
                            "max_input_tokens": 128000,
                            "supports_function_calling": True,
                        }
                    }
                ),
            )
        )

        counts = refresh_model_catalog(db_session)
        assert counts["sources"] == ["litellm"]
        assert counts["errors"][0].startswith("ai-model-directory:")

        query = select(LLMModel).where(
            LLMModel.provider == "openai",
            LLMModel.model_id == "gpt-4o-mini",
        )
        row = db_session.scalars(query).first()
        assert row is not None
        assert row.source == "fetched"
