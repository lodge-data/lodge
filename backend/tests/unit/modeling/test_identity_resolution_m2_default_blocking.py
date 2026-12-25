"""M2 encoder as the default blocking lane + the LLM-judge authoritative score.

When the deployment configures the entity encoder (env), the default resolution
contract gains the embedding_ann ANN lane pointed at it."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.core.llm.dispatch import EmbeddingConfig
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates import entity_embedder as ee
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    default_entity_encoder_blocking_fields,
)
from backend.modules.ontology.identity_resolution.contracts import validate_blocking_config

pytestmark = pytest.mark.unit


def _set_encoder_env(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> None:
    monkeypatch.setenv(ee.ENTITY_ENCODER_MODEL_VERSION_ENV, overrides.get("version", "encoder-v2"))
    monkeypatch.setenv(ee.ENTITY_ENCODER_MODEL_ENV, overrides.get("model", "/models/encoder-v2"))
    for key, env in (
        ("provider", ee.ENTITY_ENCODER_PROVIDER_ENV),
        ("base_url", ee.ENTITY_ENCODER_BASE_URL_ENV),
        ("top_k", ee.ENTITY_ENCODER_TOP_K_ENV),
        ("max_distance", ee.ENTITY_ENCODER_MAX_DISTANCE_ENV),
        ("artifact_sha256", ee.ENTITY_ENCODER_ARTIFACT_SHA256_ENV),
    ):
        if key in overrides:
            monkeypatch.setenv(env, overrides[key])


def test_no_env_yields_no_encoder_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    for env in (ee.ENTITY_ENCODER_MODEL_VERSION_ENV, ee.ENTITY_ENCODER_MODEL_ENV):
        monkeypatch.delenv(env, raising=False)
    assert default_entity_encoder_blocking_fields() == {}


def test_env_yields_local_encoder_fields_passing_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_encoder_env(monkeypatch)
    fields = default_entity_encoder_blocking_fields()

    assert fields["embedding_model_version"] == "encoder-v2"
    assert fields["embedding_model"] == "/models/encoder-v2"
    assert fields["embedding_provider"] == "local"  # default: in-process, no serving
    assert fields["embedding_top_k"] == 50
    assert fields["embedding_max_distance"] == 0.5
    assert "embedding_base_url" not in fields  # local needs no URL

    # The merged default config must pass the contract validator.
    validate_blocking_config(
        {
            "blocking_rules": ["canonical_name_normalized", "weak_identifier", "embedding_ann"],
            **fields,
        }
    )


def test_env_top_k_and_distance_override(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_encoder_env(
        monkeypatch,
        top_k="120",
        max_distance="0.3",
        provider="openai",
        base_url="http://enc:8000/v1",
        artifact_sha256="a" * 64,
    )
    fields = default_entity_encoder_blocking_fields()
    assert fields["embedding_top_k"] == 120
    assert fields["embedding_max_distance"] == 0.3
    assert fields["embedding_provider"] == "openai"
    assert fields["embedding_base_url"] == "http://enc:8000/v1"
    assert fields["embedding_artifact_sha256"] == "a" * 64


def test_default_contract_gains_embedding_ann_when_encoder_configured(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    _set_encoder_env(monkeypatch)

    contract = ir.ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",  # probabilistic_auto -> uses blocking
    )

    assert contract.strategy == "probabilistic_auto"
    rules = contract.splink_blocking_config["blocking_rules"]
    assert "embedding_ann" in rules
    assert contract.splink_blocking_config["embedding_model_version"] == "encoder-v2"
    assert contract.splink_blocking_config["embedding_provider"] == "local"


def test_default_contract_stays_name_only_without_encoder(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    for env in (ee.ENTITY_ENCODER_MODEL_VERSION_ENV, ee.ENTITY_ENCODER_MODEL_ENV):
        monkeypatch.delenv(env, raising=False)

    contract = ir.ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
    )

    assert "embedding_ann" not in contract.splink_blocking_config["blocking_rules"]


# --- The default: the project's ACTIVE configured embedder (hosted, no in-house model) ---


def _embedder_cfg(
    model: str = "text-embedding-3-large", provider: str = "openai"
) -> EmbeddingConfig:
    return EmbeddingConfig(
        api_key="k", base_url=None, model=model, dimensions=3072, provider=provider
    )


def test_default_fields_use_active_embedder_when_no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for env in (ee.ENTITY_ENCODER_MODEL_VERSION_ENV, ee.ENTITY_ENCODER_MODEL_ENV):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_embedder", lambda _s, **_kwargs: _embedder_cfg()
    )

    fields = default_entity_encoder_blocking_fields(session=object())

    assert fields["embedding_provider"] == ee.ACTIVE_EMBEDDER_PROVIDER
    assert fields["embedding_model"] == "text-embedding-3-large"
    # Version encodes the embedder identity (so a change invalidates the tag).
    assert fields["embedding_model_version"] == "active-openai-text-embedding-3-large-1024"
    validate_blocking_config(
        {
            "blocking_rules": ["canonical_name_normalized", "weak_identifier", "embedding_ann"],
            **fields,
        }
    )


def test_env_override_wins_over_active_embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ee.ENTITY_ENCODER_MODEL_VERSION_ENV, "encoder-v2")
    monkeypatch.setenv(ee.ENTITY_ENCODER_MODEL_ENV, "/models/encoder-v2")
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_embedder", lambda _s, **_kwargs: _embedder_cfg()
    )
    fields = default_entity_encoder_blocking_fields(session=object())
    assert fields["embedding_provider"] == "local"  # the in-house override wins
    assert fields["embedding_model_version"] == "encoder-v2"


def test_no_env_no_session_yields_no_lane(monkeypatch: pytest.MonkeyPatch) -> None:
    for env in (ee.ENTITY_ENCODER_MODEL_VERSION_ENV, ee.ENTITY_ENCODER_MODEL_ENV):
        monkeypatch.delenv(env, raising=False)
    assert default_entity_encoder_blocking_fields() == {}


def test_active_embedder_builds_and_resolves_version(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeProvider:
        async def embed_texts(self, texts):
            return [[0.1] * ee.EMBEDDING_DIMENSION for _ in texts]

    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_embedder", lambda _s, **_kwargs: _embedder_cfg()
    )
    captured = {}

    def _fake_build(cfg):
        captured["dim"] = cfg.dimensions
        return _FakeProvider()

    monkeypatch.setattr(ee, "build_embedding_provider", _fake_build)

    built = ee.entity_embedder_from_blocking_config(
        {
            "embedding_provider": "active",
            "embedding_model": "text-embedding-3-large",
            "embedding_model_version": "active-openai-text-embedding-3-large-1024",
        },
        session=object(),
    )
    assert built is not None
    embed_texts, version = built
    assert version == "active-openai-text-embedding-3-large-1024"
    assert captured["dim"] == ee.EMBEDDING_DIMENSION  # forced to the Matryoshka width
    vecs = embed_texts(["Acme"])
    assert len(vecs[0]) == ee.EMBEDDING_DIMENSION


def test_active_embedder_mismatch_goes_dark(monkeypatch: pytest.MonkeyPatch) -> None:
    # The project's embedder changed since the contract was compiled: skip the lane
    # rather than mix two embedders' vectors under one version tag.
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_embedder",
        lambda _s, **_kwargs: _embedder_cfg(model="new-model"),
    )
    built = ee.entity_embedder_from_blocking_config(
        {
            "embedding_provider": "active",
            "embedding_model": "text-embedding-3-large",
            "embedding_model_version": "active-openai-text-embedding-3-large-1024",
        },
        session=object(),
    )
    assert built is None


def test_active_embedder_requires_session() -> None:
    built = ee.entity_embedder_from_blocking_config(
        {
            "embedding_provider": "active",
            "embedding_model": "text-embedding-3-large",
            "embedding_model_version": "active-openai-text-embedding-3-large-1024",
        },
    )
    assert built is None  # no session -> can't resolve the active embedder


def test_active_embedder_skipped_when_no_embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(_s):
        raise RuntimeError("no embedder configured")

    monkeypatch.setattr("backend.core.llm.dispatch.get_active_embedder", _raise)
    built = ee.entity_embedder_from_blocking_config(
        {
            "embedding_provider": "active",
            "embedding_model": "m",
            "embedding_model_version": "active-x",
        },
        session=object(),
    )
    assert built is None
    # And the default-fields helper returns {} (name+identifier only) in that case.
    for env in (ee.ENTITY_ENCODER_MODEL_VERSION_ENV, ee.ENTITY_ENCODER_MODEL_ENV):
        monkeypatch.delenv(env, raising=False)
    assert default_entity_encoder_blocking_fields(session=object()) == {}


def test_model_asset_embedder_uses_governed_inference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import contextmanager

    project_id = uuid.uuid4()
    deployment_id = uuid.uuid4()
    version_id = uuid.uuid4()
    baked_version = f"model-asset-{version_id}-{'a' * 12}"

    class _Session:
        committed = False

        def commit(self) -> None:
            self.committed = True

    session = _Session()
    encoder = SimpleNamespace(
        deployment_id=deployment_id,
        embedding_version=baked_version,
    )

    @contextmanager
    def reader(*_args, **_kwargs):
        yield session, encoder

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates.model_asset_encoder."
        "model_asset_reader",
        reader,
    )
    admission = SimpleNamespace(request_id=uuid.uuid4(), replay=None)
    monkeypatch.setattr(
        "backend.modules.modeling.inference.admit_inference",
        lambda *_args, **_kwargs: admission,
    )
    monkeypatch.setattr(
        "backend.modules.modeling.inference.execute_inference",
        lambda _request_id: SimpleNamespace(
            predictions=[{"embedding": [0.25] * ee.EMBEDDING_DIMENSION}]
        ),
    )

    built = ee.entity_embedder_from_blocking_config(
        {
            "embedding_provider": ee.MODEL_ASSET_PROVIDER,
            "embedding_model": "encoder-v2",
            "embedding_model_version": baked_version,
            "embedding_project_id": str(project_id),
            "embedding_deployment_id": str(deployment_id),
        },
        session=session,
    )

    assert built is not None
    embed_texts, model_version = built
    assert model_version == baked_version
    assert embed_texts(["Acme"])[0][0] == 0.25
    assert session.committed is True
