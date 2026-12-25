"""Tests for LLM model seed supplement behavior."""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.models.pipelines.llm_models import LLMModel

pytestmark = pytest.mark.integration


class TestApplySeedSupplements:
    def test_inserts_only_missing_entries(self, db_session: Session):
        from backend.core.llm.registry import apply_seed_supplements
        from backend.core.llm.seed_models import SEED_MODELS

        # Pre-populate one seed as fetched to prove supplements skip it.
        sample = SEED_MODELS[0]
        db_session.add(
            LLMModel(
                provider=sample["provider"],
                model_id=sample["model_id"],
                display_name="pre-existing",
                source="fetched",
                enabled=True,
            )
        )
        db_session.commit()

        inserted = apply_seed_supplements(db_session)
        assert inserted == len(SEED_MODELS) - 1

        query = select(LLMModel).where(
            LLMModel.provider == sample["provider"],
            LLMModel.model_id == sample["model_id"],
        )
        row = db_session.scalars(query).first()
        assert row is not None
        assert row.source == "fetched"
        assert row.display_name == "pre-existing"

    def test_minimax_m27_variants_are_seeded(self):
        from backend.core.llm.seed_models import SEED_MODELS

        ids = {(m["provider"], m["model_id"]) for m in SEED_MODELS}
        assert ("minimax", "MiniMax-M2.7") in ids
        assert ("minimax", "MiniMax-M2.7-highspeed") in ids

    def test_google_ai_studio_chat_models_are_seeded(self):
        from backend.core.llm.seed_models import SEED_MODELS

        ids = {(m["provider"], m["model_id"]) for m in SEED_MODELS}
        assert ("google_ai_studio", "gemini-3.5-flash") in ids
        assert ("google_ai_studio", "gemini-3.1-flash-lite") in ids
        assert ("google_ai_studio", "gemini-3.1-pro-preview") in ids
