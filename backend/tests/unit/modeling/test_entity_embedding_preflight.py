"""Automatic entity-embedding: encoder factory routing + refresh/reconcile.

The ANN candidate lane blocks on entity vectors, so resolution embeds entities
before generating candidates (preflight) and a background reconciler embeds them
proactively across a project. These tests pin the config routing (which
contracts get embedded, which are skipped loudly) without loading a real encoder
-- the embedding itself is covered by the refresh tests.
"""

from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

import pytest

from backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation import (
    embedding_refresh_batch_size,
    reconcile_project_entity_embeddings,
    refresh_contract_entity_embeddings,
    run_resolution_embedding_preflight,
)
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    ENTITY_ENCODER_MODEL_ROOT_ENV,
    build_entity_embedder,
    entity_embedder_from_blocking_config,
)

_HTTP_ENCODER = {
    "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
    "embedding_model_version": "encoder-pilot-1024",
    "embedding_model": "text-embedding-3-large",
    "embedding_provider": "openai",
}


def test_embedder_config_requires_version_and_model() -> None:
    assert entity_embedder_from_blocking_config(None) is None
    assert entity_embedder_from_blocking_config({}) is None
    # version without model, and model without version, are both incomplete.
    assert entity_embedder_from_blocking_config({"embedding_model_version": "v1"}) is None
    assert entity_embedder_from_blocking_config({"embedding_model": "m"}) is None


def test_embedder_config_builds_callable_and_version_for_http_encoder() -> None:
    built = entity_embedder_from_blocking_config(_HTTP_ENCODER)
    assert built is not None
    embed_texts, model_version = built
    assert callable(embed_texts)
    assert model_version == "encoder-pilot-1024"


def test_remote_embedding_refresh_uses_safe_or_configured_batch_size() -> None:
    assert embedding_refresh_batch_size(_HTTP_ENCODER) == 16
    assert embedding_refresh_batch_size({**_HTTP_ENCODER, "embedding_batch_size": 12}) == 12
    assert embedding_refresh_batch_size({**_HTTP_ENCODER, "embedding_provider": "local"}) == 256


def test_local_encoder_path_outside_allowed_root_is_refused(monkeypatch) -> None:
    # Loading a local SentenceTransformer deserializes torch checkpoints (code
    # execution on load) from an operator-writable contract path; with a root
    # configured, a path outside it must be refused BEFORE any model load.
    monkeypatch.setenv(ENTITY_ENCODER_MODEL_ROOT_ENV, "/srv/lodge/encoders")
    with pytest.raises(ValueError, match="outside allowed root"):
        build_entity_embedder(provider="local", model="/etc/passwd")


def test_refresh_is_noop_without_embedding_ann_rule() -> None:
    # No embedding_ann blocking -> the refresh must not touch the session.
    contract = SimpleNamespace(
        entity_type_name="person",
        splink_blocking_config={"blocking_rules": ["canonical_name_normalized"]},
    )
    sentinel = object()  # any attribute access on the session would raise
    assert (
        refresh_contract_entity_embeddings(
            sentinel,  # type: ignore[arg-type]
            tenant_id=None,
            project_id=None,  # type: ignore[arg-type]
            contract=contract,
        )
        is None
    )


def test_refresh_warns_when_ann_configured_but_no_encoder(caplog) -> None:
    # embedding_ann is on but no encoder is declared -> loud skip, never a
    # silent resolve against stale vectors.
    contract = SimpleNamespace(
        entity_type_name="organization",
        splink_blocking_config={
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "encoder-pilot-1024",
            # no embedding_model -> not buildable
        },
    )
    with caplog.at_level(
        logging.WARNING,
        logger="backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation",
    ):
        result = refresh_contract_entity_embeddings(
            object(),  # type: ignore[arg-type]
            tenant_id=None,
            project_id=None,  # type: ignore[arg-type]
            contract=contract,
        )
    assert result is None
    assert any("no encoder is set" in r.getMessage() for r in caplog.records)


def test_refresh_probes_progress_before_each_embedding_batch(monkeypatch) -> None:
    contract = SimpleNamespace(
        entity_type_name="organization",
        splink_blocking_config=_HTTP_ENCODER,
    )
    checkpoints: list[str] = []
    embedded_batches: list[list[str]] = []

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.entity_embedder_from_blocking_config",
        lambda *_args, **_kwargs: (
            lambda texts: embedded_batches.append(texts) or [[0.0] * 1024 for _ in texts],
            "encoder-pilot-1024",
        ),
    )

    refresh_kwargs: dict[str, object] = {}

    def _refresh(_session, embed_texts, **kwargs):
        refresh_kwargs.update(kwargs)
        embed_texts(["first"])
        embed_texts(["second"])
        return {"entities": 2, "embedded": 2, "skipped": 0, "removed": 0}

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.refresh_entity_embeddings",
        _refresh,
    )

    result = refresh_contract_entity_embeddings(
        object(),  # type: ignore[arg-type]
        tenant_id=None,
        project_id=uuid.uuid4(),
        contract=contract,
        batch_checkpoint=lambda: checkpoints.append("checkpoint"),
    )

    assert result == {"entities": 2, "embedded": 2, "skipped": 0, "removed": 0}
    assert checkpoints == ["checkpoint", "checkpoint"]
    assert embedded_batches == [["first"], ["second"]]
    assert refresh_kwargs["batch_size"] == 16
    assert refresh_kwargs["prune_archived"] is True


def test_resolution_preflight_retains_archived_vectors_for_fixpoint_cache(
    monkeypatch,
) -> None:
    observed: list[bool] = []
    monkeypatch.delenv("LODGE_SKIP_EMBEDDING_PREFLIGHT", raising=False)
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.refresh_contract_entity_embeddings",
        lambda *_args, **kwargs: observed.append(kwargs["prune_archived"]) or {},
    )

    run_resolution_embedding_preflight(
        object(),  # type: ignore[arg-type]
        tenant_id=None,
        project_id=uuid.uuid4(),
        contract=SimpleNamespace(),  # type: ignore[arg-type]
    )

    assert observed == [False]


def test_resolution_preflight_honors_out_of_band_reconcile(monkeypatch) -> None:
    monkeypatch.setenv("LODGE_SKIP_EMBEDDING_PREFLIGHT", "1")
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates."
        "embedding_reconciliation.refresh_contract_entity_embeddings",
        lambda *_args, **_kwargs: pytest.fail("refresh should be skipped"),
    )

    assert (
        run_resolution_embedding_preflight(
            object(),  # type: ignore[arg-type]
            tenant_id=None,
            project_id=uuid.uuid4(),
            contract=SimpleNamespace(),  # type: ignore[arg-type]
        )
        is None
    )


def test_reconcile_skips_non_ann_and_unconfigured_contracts() -> None:
    # The project reconciler loops every enabled contract: non-ANN contracts and
    # ANN contracts without an encoder are skipped, returning no per-type stats
    # (and never touching an embedder).
    contracts = [
        SimpleNamespace(
            id=uuid.uuid4(),
            entity_type_name="non_ann",
            tenant_id=None,
            splink_blocking_config={"blocking_rules": ["canonical_name_normalized"]},
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            entity_type_name="ann_no_encoder",
            tenant_id=None,
            splink_blocking_config={
                "blocking_rules": ["embedding_ann"],
                "embedding_model_version": "v1",  # no embedding_model -> not buildable
            },
        ),
    ]

    class _Result:
        def all(self) -> list:
            return contracts

    session = SimpleNamespace(exec=lambda _stmt: _Result())
    results = reconcile_project_entity_embeddings(
        session,  # type: ignore[arg-type]
        project_id=uuid.uuid4(),
    )
    assert results == {}
