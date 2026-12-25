"""Build the entity-embedding callable from a contract/CLI encoder config.

Entity embeddings (the vectors the ANN candidate lane blocks on) are produced
by the project's M2 encoder, NOT the document-chunk embedder. This module is
the single place that turns an encoder config -- a local SentenceTransformer
directory on dev, or an OpenAI-compatible served endpoint in production -- into
the ``embed_texts`` callable that :func:`refresh_entity_embeddings` consumes.

The resolution preflight (and the async embedding worker that will follow) and
the manual ``ontology_entity_embeddings_refresh`` script build their embedder
here, so there is exactly one local/HTTP code path and no train/serve skew
between them.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import uuid
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

from backend.core.embeddings.factory import build_embedding_provider
from backend.core.enterprise_hooks import LODGE_AI_DISABLED_DETAIL, lodge_ai_scoring_entitled
from backend.core.llm.dispatch import EmbeddingConfig
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION
from backend.modules.metering.customer_ai import AINotConfiguredError, refuse_platform_ai
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    EmbedTexts,
)

logger = logging.getLogger(__name__)

# splink_blocking_config.embedding_provider sentinel: the blocking lane uses the
# project's ACTIVE configured embedder (get_active_embedder) -- "their normal
# embedder", resolved at embed time. The in-house encoder-v2 stays an explicit
# (env) override for when it is served.
ACTIVE_EMBEDDER_PROVIDER = "active"

# Contract-pinned Lodge M2 Model Asset. The contract stores governed IDs, not
# the Azure hostname; the deployment row remains the source of serving truth.
MODEL_ASSET_PROVIDER = "lodge_model_asset"

# Local SentenceTransformer dir (Apple Silicon dev, no serving stack); vLLM
# needs CUDA so this is the dev path. Any other provider goes through the
# shared OpenAI-compatible HTTP factory.
LOCAL_PROVIDER = "local"

# When set, the local encoder path must live under this root. Loading a
# SentenceTransformer deserializes torch checkpoints, which can execute code on
# load, and the path comes from operator-writable contract config, so
# ``_assert_local_model_path_allowed`` (below) constrains it to this root.
ENTITY_ENCODER_MODEL_ROOT_ENV = "LODGE_ENTITY_ENCODER_MODEL_ROOT"

# Deployment-sourced default M2 encoder (like the learned-scorer URL, serving
# location stays out of the contract row). When MODEL_VERSION + MODEL are set,
# the default resolution contract gains the embedding_ann lane pointed at this
# encoder. PROVIDER defaults to ``local`` (the ~1-2GB bi-encoder loads in-process,
# no serving infra); BASE_URL/API_KEY_ENV apply only to a served provider.
ENTITY_ENCODER_MODEL_VERSION_ENV = "LODGE_ENTITY_ENCODER_MODEL_VERSION"
ENTITY_ENCODER_MODEL_ENV = "LODGE_ENTITY_ENCODER_MODEL"
ENTITY_ENCODER_PROVIDER_ENV = "LODGE_ENTITY_ENCODER_PROVIDER"
ENTITY_ENCODER_BASE_URL_ENV = "LODGE_ENTITY_ENCODER_BASE_URL"
ENTITY_ENCODER_API_KEY_ENV_ENV = "LODGE_ENTITY_ENCODER_API_KEY_ENV"
ENTITY_ENCODER_ARTIFACT_SHA256_ENV = "LODGE_ENTITY_ENCODER_ARTIFACT_SHA256"
ENTITY_ENCODER_TOP_K_ENV = "LODGE_ENTITY_ENCODER_TOP_K"
ENTITY_ENCODER_MAX_DISTANCE_ENV = "LODGE_ENTITY_ENCODER_MAX_DISTANCE"
_DEFAULT_ENTITY_ENCODER_TOP_K = 50
_DEFAULT_ENTITY_ENCODER_MAX_DISTANCE = 0.5


def _assert_local_model_path_allowed(model_path: str) -> None:
    allowed_root = os.environ.get(ENTITY_ENCODER_MODEL_ROOT_ENV, "").strip()
    if allowed_root and not Path(model_path).resolve().is_relative_to(Path(allowed_root).resolve()):
        raise ValueError(
            f"entity encoder path {model_path!r} is outside allowed root {allowed_root!r}"
        )


# A local encoder is ~1-2GB to load; the resolution preflight (and the fixpoint
# loop / multi-type recompile that calls it repeatedly) would otherwise reload
# it every run. Cache the loaded model by (path, dim) so it loads once.
_LOCAL_MODEL_CACHE: dict[str, Any] = {}


def build_entity_embedder(
    *,
    provider: str,
    model: str,
    base_url: str | None = None,
    api_key_env: str = "OPENAI_API_KEY",
    expected_artifact_sha256: str | None = None,
    request_concurrency: int = 1,
) -> EmbedTexts:
    """Return an ``embed_texts(list[str]) -> list[list[float]]`` for the encoder.

    ``provider="local"`` loads a SentenceTransformer from the ``model`` path and
    truncates to :data:`EMBEDDING_DIMENSION` (the Matryoshka width the column
    and ANN query share). Any other provider is built through
    :func:`build_embedding_provider` with the key from ``api_key_env``.
    """

    if provider == LOCAL_PROVIDER:
        # A pre-plan-change contract row can still carry provider="local";
        # refuse loudly at load time instead of running the in-house
        # encoder on a Business deployment.
        if not lodge_ai_scoring_entitled():
            raise ValueError(LODGE_AI_DISABLED_DETAIL)
        if expected_artifact_sha256:
            raise ValueError(
                "embedding_artifact_sha256 requires an artifact-reporting served encoder"
            )
        resolved_path = str(Path(model).expanduser())
        _assert_local_model_path_allowed(resolved_path)
        # Imported lazily: sentence-transformers is a training-stack dep, not
        # required for projects that use a served encoder.
        try:
            from sentence_transformers import SentenceTransformer
        except ModuleNotFoundError as exc:
            raise ValueError(
                "the local entity encoder requires the 'sentence-transformers' "
                "package, which ships with the training extras rather than the "
                "base backend requirements. Install it in the worker environment "
                "(e.g. uv ... --with 'sentence-transformers>=3.0.0,<6.0.0')."
            ) from exc

        cache_key = f"{resolved_path}::{EMBEDDING_DIMENSION}"
        local_model = _LOCAL_MODEL_CACHE.get(cache_key)
        if local_model is None:
            local_model = SentenceTransformer(resolved_path, truncate_dim=EMBEDDING_DIMENSION)
            _LOCAL_MODEL_CACHE[cache_key] = local_model

        def embed_texts(texts: list[str]) -> list[list[float]]:
            vectors = local_model.encode(texts, normalize_embeddings=True)
            return [vector.tolist() for vector in vectors]

        return embed_texts

    # The key comes from the deployment environment, never the customer.
    refuse_platform_ai("embedding")
    return _remote_embed_texts(
        build_embedding_provider(
            EmbeddingConfig(
                provider=provider,
                model=model,
                api_key=os.environ.get(api_key_env, ""),
                base_url=base_url,
                dimensions=EMBEDDING_DIMENSION,
                expected_artifact_sha256=expected_artifact_sha256,
            )
        ),
        request_concurrency=request_concurrency,
    )


def _remote_embed_texts(provider: Any, *, request_concurrency: int = 1) -> EmbedTexts:
    """Wrap an async ``EmbeddingProvider`` as the sync ``embed_texts`` callable
    ``refresh_entity_embeddings`` consumes.

    The provider owns an async HTTP client and connection pool. Reusing it
    across a fresh ``asyncio.run`` loop per batch makes every batch's first
    request hit a closed-loop transport and rely on an internal retry. Keep one
    loop on one worker thread for the lifetime of this embedder instead.
    """

    if request_concurrency < 1:
        raise ValueError("request_concurrency must be positive")
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="entity-embedder")
    loop_by_thread: dict[str, asyncio.AbstractEventLoop] = {}

    async def embed_concurrently(texts: list[str]) -> list[list[float]]:
        if request_concurrency == 1 or len(texts) == 1:
            return await provider.embed_texts(texts)
        chunk_size = max(1, (len(texts) + request_concurrency - 1) // request_concurrency)
        chunks = [texts[index : index + chunk_size] for index in range(0, len(texts), chunk_size)]
        batches = await asyncio.gather(*(provider.embed_texts(chunk) for chunk in chunks))
        return [vector for batch in batches for vector in batch]

    def run_on_embedder_loop(texts: list[str]) -> list[list[float]]:
        loop = loop_by_thread.get("loop")
        if loop is None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop_by_thread["loop"] = loop
        return loop.run_until_complete(embed_concurrently(texts))

    def embed_texts(texts: list[str]) -> list[list[float]]:
        # Run under the caller's context so the tenant, principal and project
        # scope reach the provider's funding admission on the embedder thread.
        context = contextvars.copy_context()
        return executor.submit(context.run, run_on_embedder_loop, texts).result()

    weakref.finalize(embed_texts, executor.shutdown, False, cancel_futures=True)

    return embed_texts


def effective_embedding_provider(blocking_config: dict | None) -> str:
    """The provider the runtime actually uses for a contract's embedding
    config: omitted/blank defaults to the local in-house encoder. The
    contract validator shares this so persist-time policy (e.g. the
    Business-plan local-encoder rejection) can't drift from load time.
    """

    return str((blocking_config or {}).get("embedding_provider") or LOCAL_PROVIDER).strip()


def entity_embedder_from_blocking_config(
    blocking_config: dict | None,
    *,
    session: Any = None,
    actor_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    requester_authority: dict | None = None,
    contract_id: uuid.UUID | None = None,
    contract_version: int | None = None,
) -> tuple[EmbedTexts, str] | None:
    """Build the embedder from a contract's ``splink_blocking_config``.

    Returns ``(embed_texts, model_version)`` when the contract declares an
    encoder (``embedding_model_version`` + ``embedding_model``), or ``None``
    when auto-embedding is not configured for this contract -- the caller then
    skips the embedding preflight loudly rather than guessing an encoder.

    ``embedding_provider == "active"`` (the default) resolves the project's
    configured embedder via ``get_active_embedder``; ``session`` is required for
    that path (the credentials are resolved fresh at embed time).
    """

    config = blocking_config or {}
    model_version = str(config.get("embedding_model_version") or "").strip()
    model = str(config.get("embedding_model") or "").strip()
    if not model_version or not model:
        return None
    provider = effective_embedding_provider(config)
    if provider == ACTIVE_EMBEDDER_PROVIDER:
        return _active_embedder_for_contract(session, baked_version=model_version)
    if provider == MODEL_ASSET_PROVIDER:
        return _model_asset_embedder_for_contract(
            session,
            config=config,
            baked_version=model_version,
            actor_id=actor_id,
            project_id=project_id,
            requester_authority=requester_authority,
            contract_id=contract_id,
            contract_version=contract_version,
        )
    embed_texts = build_entity_embedder(
        provider=provider,
        model=model,
        base_url=(config.get("embedding_base_url") or None),
        api_key_env=str(config.get("embedding_api_key_env") or "OPENAI_API_KEY"),
        expected_artifact_sha256=(config.get("embedding_artifact_sha256") or None),
        request_concurrency=int(config.get("embedding_request_concurrency") or 1),
    )
    return embed_texts, model_version


def active_embedder_model_version(cfg: EmbeddingConfig) -> str:
    """Stable model-version tag for the active-embedder blocking lane. Encodes the
    embedder identity so changing the project's embedder changes the tag (which the
    refresh + ANN-query paths share, so old/new vectors never mix)."""

    return f"active-{cfg.provider}-{cfg.model}-{EMBEDDING_DIMENSION}"


def build_active_embedder(cfg: EmbeddingConfig, *, request_concurrency: int = 1) -> EmbedTexts:
    """``embed_texts`` for the project's configured embedder, forced to the
    Matryoshka width the ANN column/query share. Hosted (API) -- no local model,
    no serving stack. ``request_concurrency`` splits one call's texts across
    that many simultaneous provider requests."""

    provider = build_embedding_provider(replace(cfg, dimensions=EMBEDDING_DIMENSION))
    return _remote_embed_texts(provider, request_concurrency=request_concurrency)


def _active_embedder_for_contract(
    session: Any, *, baked_version: str
) -> tuple[EmbedTexts, str] | None:
    if session is None:
        return None
    from backend.core.llm.dispatch import embedder_or_none
    from backend.core.ops.spend_gate import SpendLimitExceededError

    try:
        # None when no embedding model is set up at all: the lane is skipped.
        cfg = embedder_or_none(session)
    except SpendLimitExceededError:
        # Distinct from "none is configured" on purpose. A budget stop is
        # a billing state an operator can clear; reporting it as a missing
        # embedder sends them to the wrong settings page. Re-raised rather
        # than swallowed so the caller decides, because silently dropping
        # the ANN lane changes which candidates resolution considers.
        raise
    except AINotConfiguredError:
        # A customer-only workspace without its own embedding model: surface
        # the refusal so the run shows "connect your AI", not a silently
        # narrower candidate set.
        raise
    except Exception:
        cfg = None
    if cfg is None:
        logger.warning(
            "embedding_ann lane uses the active project embedder, but none is "
            "configured; skipping the embedding lane for this contract"
        )
        return None
    # The contract baked the embedder identity at compile time. If the project's
    # embedder changed, tagging new vectors with the baked version would mix two
    # embedders' vectors under one tag -- go dark + loud until recompile instead.
    if active_embedder_model_version(cfg) != baked_version:
        logger.warning(
            "active embedder (%s/%s) differs from the contract-baked %r; embedding_ann "
            "lane skipped until the contract is recompiled (--sync-default-contracts)",
            cfg.provider,
            cfg.model,
            baked_version,
        )
        return None
    return build_active_embedder(cfg), baked_version


def default_entity_encoder_blocking_fields(
    session: Any = None,
    *,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """The default `splink_blocking_config` encoder fields for a resolution
    contract, or ``{}`` when no embedder is available.

    Precedence:
    1. Explicit in-house encoder override via ``LODGE_ENTITY_ENCODER_MODEL`` +
       ``_MODEL_VERSION`` (e.g. a served/local encoder-v2).
    2. The project's approved default Lodge M2 Model Asset deployment.
    3. Otherwise the project's ACTIVE configured embedder (``get_active_embedder``)
       -- "their normal embedder", a hosted API, no model to serve. Requires
       ``session``; the embedder identity is baked into ``embedding_model_version``
       so the version-tagged refresh + ANN-query paths agree.
    4. ``{}`` -- no embedder, so the embedding_ann lane is omitted (the caller keeps
       name + identifier blocking only).
    """

    model_version = os.environ.get(ENTITY_ENCODER_MODEL_VERSION_ENV, "").strip()
    model = os.environ.get(ENTITY_ENCODER_MODEL_ENV, "").strip()
    top_k = _env_int(ENTITY_ENCODER_TOP_K_ENV, _DEFAULT_ENTITY_ENCODER_TOP_K)
    max_distance = _env_float(ENTITY_ENCODER_MAX_DISTANCE_ENV, _DEFAULT_ENTITY_ENCODER_MAX_DISTANCE)
    # Business plan: the in-house encoder override is a Lodge-AI backend;
    # fall through to the project's own configured embedder instead.
    if model_version and model and lodge_ai_scoring_entitled():
        fields: dict[str, Any] = {
            "embedding_model_version": model_version,
            "embedding_model": model,
            "embedding_provider": (
                os.environ.get(ENTITY_ENCODER_PROVIDER_ENV, "").strip() or LOCAL_PROVIDER
            ),
            "embedding_top_k": top_k,
            "embedding_max_distance": max_distance,
        }
        base_url = os.environ.get(ENTITY_ENCODER_BASE_URL_ENV, "").strip()
        if base_url:
            fields["embedding_base_url"] = base_url
        api_key_env = os.environ.get(ENTITY_ENCODER_API_KEY_ENV_ENV, "").strip()
        if api_key_env:
            fields["embedding_api_key_env"] = api_key_env
        artifact_sha256 = os.environ.get(ENTITY_ENCODER_ARTIFACT_SHA256_ENV, "").strip()
        if artifact_sha256:
            fields["embedding_artifact_sha256"] = artifact_sha256
        return fields

    if session is not None and project_id is not None and lodge_ai_scoring_entitled():
        from backend.modules.ontology.identity_resolution.entity_encoder_models import (
            default_ready_entity_encoder,
        )

        encoder = default_ready_entity_encoder(session, project_id=project_id)
        if encoder is not None:
            return {
                "embedding_model_version": encoder.embedding_version,
                "embedding_model": encoder.served_model_id,
                "embedding_provider": MODEL_ASSET_PROVIDER,
                "embedding_model_asset_id": str(encoder.model_id),
                "embedding_model_version_id": str(encoder.model_version_id),
                "embedding_deployment_id": str(encoder.deployment_id),
                "embedding_artifact_sha256": encoder.artifact_sha256,
                "embedding_top_k": top_k,
                "embedding_max_distance": max_distance,
            }

    if session is not None:
        from backend.core.llm.dispatch import embedder_or_none

        try:
            # Provenance stamping only: this reads the embedder's identity
            # to label vectors and never calls it, so it must not be
            # refused for spend. Gating it would blank the model-version
            # fields on an over-budget tenant's records.
            cfg = embedder_or_none(session, enforce_spend_limits=False)
        except AINotConfiguredError:
            raise
        except Exception:
            cfg = None
        if cfg is not None:
            return {
                "embedding_model_version": active_embedder_model_version(cfg),
                "embedding_model": cfg.model,
                "embedding_provider": ACTIVE_EMBEDDER_PROVIDER,
                "embedding_top_k": top_k,
                "embedding_max_distance": max_distance,
            }
    return {}


def _model_asset_embedder_for_contract(
    session: Any,
    *,
    config: dict[str, Any],
    baked_version: str,
    actor_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    requester_authority: dict | None = None,
    contract_id: uuid.UUID | None = None,
    contract_version: int | None = None,
) -> tuple[EmbedTexts, str] | None:
    if session is None:
        return None
    from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
        model_asset_embedder,
    )

    return model_asset_embedder(
        session,
        config=config,
        baked_version=baked_version,
        actor_id=actor_id,
        project_id=project_id,
        requester_authority=requester_authority,
        contract_id=contract_id,
        contract_version=contract_version,
    )


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if 0.0 <= value <= 1.0 else default


__all__ = [
    "LOCAL_PROVIDER",
    "MODEL_ASSET_PROVIDER",
    "build_entity_embedder",
    "effective_embedding_provider",
    "entity_embedder_from_blocking_config",
]
