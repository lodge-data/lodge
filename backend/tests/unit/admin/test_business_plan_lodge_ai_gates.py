"""Business-plan gates for the Lodge-AI learned resolution backends.

The single M3 switch (``learned_scorer_remote_url``), the in-house M2
encoder default, the local-encoder load path, the contract validator,
and the audit-event delivery enqueue must all read as "not available"
on a Business deployment regardless of env configuration.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    ENTITY_ENCODER_MODEL_ENV,
    ENTITY_ENCODER_MODEL_VERSION_ENV,
    build_entity_embedder,
    default_entity_encoder_blocking_fields,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    LEARNED_SCORER_URL_ENV,
    learned_scorer_remote_url,
)
from backend.modules.ontology.identity_resolution.contracts import (
    InvalidResolutionContractError,
    validate_blocking_config,
)

pytestmark = pytest.mark.unit


def test_learned_scorer_url_is_none_on_business_even_when_env_set(monkeypatch) -> None:
    monkeypatch.setenv(LEARNED_SCORER_URL_ENV, "http://127.0.0.1:8009")
    monkeypatch.setattr(settings, "deployment_plan", "business")

    assert learned_scorer_remote_url() is None

    monkeypatch.setattr(settings, "deployment_plan", "enterprise")
    assert learned_scorer_remote_url() == "http://127.0.0.1:8009"


def test_encoder_env_override_ignored_on_business(monkeypatch) -> None:
    monkeypatch.setenv(ENTITY_ENCODER_MODEL_VERSION_ENV, "encoder-v2")
    monkeypatch.setenv(ENTITY_ENCODER_MODEL_ENV, "/models/encoder-v2")
    monkeypatch.setattr(settings, "deployment_plan", "business")

    # No session: the fallback to the project's configured embedder is
    # unavailable, so the gated env override must yield "no embedder".
    assert default_entity_encoder_blocking_fields(session=None) == {}

    monkeypatch.setattr(settings, "deployment_plan", "enterprise")
    fields = default_entity_encoder_blocking_fields(session=None)
    assert fields["embedding_model_version"] == "encoder-v2"


def test_local_encoder_load_refused_on_business(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "business")

    with pytest.raises(ValueError, match="Enterprise feature"):
        build_entity_embedder(provider="local", model="/models/encoder-v2")


def test_contract_validator_rejects_local_provider_on_business(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "business")

    with pytest.raises(InvalidResolutionContractError, match="Enterprise feature"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "encoder-v2",
                "embedding_provider": "local",
            }
        )


def test_contract_validator_treats_omitted_provider_as_local(monkeypatch) -> None:
    # The load path defaults an omitted embedding_provider to the local
    # in-house encoder, so the persist-time gate must too.
    monkeypatch.setattr(settings, "deployment_plan", "business")

    with pytest.raises(InvalidResolutionContractError, match="Enterprise feature"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "encoder-v2",
            }
        )


def test_contract_validator_rejects_non_api_key_env_name() -> None:
    # embedding_api_key_env forwards the named env var's VALUE to
    # embedding_base_url; naming arbitrary env vars is a secret
    # exfiltration sink.
    with pytest.raises(InvalidResolutionContractError, match="_API_KEY"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_provider": "openai",
                "embedding_api_key_env": "LODGE_DATABASE_URL",
            }
        )


def test_contract_validator_rejects_metadata_host_base_url() -> None:
    with pytest.raises(InvalidResolutionContractError, match="metadata"):
        validate_blocking_config(
            {
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",
                "embedding_provider": "openai",
                "embedding_api_key_env": "OPENAI_API_KEY",
                "embedding_base_url": "http://169.254.169.254/latest",
            }
        )


def test_contract_validator_accepts_api_key_env_and_https_base_url() -> None:
    validate_blocking_config(
        {
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "v1",
            "embedding_provider": "openai",
            "embedding_api_key_env": "OPENAI_API_KEY",
            "embedding_base_url": "https://embeddings.example.com/v1",
        }
    )


def test_contract_validator_allows_hosted_embedder_on_business(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "business")

    validate_blocking_config(
        {
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "gemini-embedding-001",
            "embedding_provider": "active",
        }
    )


def test_audit_delivery_enqueue_skipped_on_business(monkeypatch) -> None:
    from backend.core.ops import audit_streaming

    sends: list[str] = []
    fake_worker = SimpleNamespace(
        deliver_event=SimpleNamespace(send=lambda event_id: sends.append(event_id))
    )
    monkeypatch.setitem(sys.modules, "backend.workers.audit.streaming", fake_worker)
    monkeypatch.setattr(audit_streaming, "_any_destination_enabled", lambda session: True)
    session = SimpleNamespace()

    monkeypatch.setattr(settings, "deployment_plan", "business")
    audit_streaming.enqueue_delivery("evt-1", session)  # type: ignore[arg-type]
    assert sends == []

    monkeypatch.setattr(settings, "deployment_plan", "enterprise")
    audit_streaming.enqueue_delivery("evt-2", session)  # type: ignore[arg-type]
    assert sends == ["evt-2"]
