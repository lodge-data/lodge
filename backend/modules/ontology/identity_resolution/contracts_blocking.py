"""Blocking-config validation for resolution contracts."""

from __future__ import annotations

import logging
import re

from backend.core.enterprise_hooks import LODGE_AI_DISABLED_DETAIL, lodge_ai_scoring_entitled
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    LOCAL_PROVIDER,
    MODEL_ASSET_PROVIDER,
    effective_embedding_provider,
)
from backend.modules.ontology.identity_resolution.candidates.name_abbreviation_lane import (
    NAME_ABBREVIATION_RULE,
    validate_name_abbreviation_settings,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_blocking import (
    NAME_TRIGRAM_RULE,
    validate_name_trigram_settings,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
)

logger = logging.getLogger(__name__)

_KNOWN_BLOCKING_RULES = frozenset(
    {
        "canonical_name_normalized",
        "weak_identifier",
        NAME_TRIGRAM_RULE,
        NAME_ABBREVIATION_RULE,
        "embedding_ann",
    }
)

# One message for the contract-layer guard and the run-time backstop, naming
# every field that resolves it so a caller never has to guess the config shape.
SQL_ONLY_BLOCKING_ERROR = (
    "SQL-only blocking (exact normalized names and weak identifiers) is not permitted "
    "for candidate-generating resolution contracts: name variants such as typos would "
    "never become candidate pairs. Set splink_blocking_config.blocking_rules to "
    '["canonical_name_normalized", "weak_identifier", "name_trigram"] for fuzzy name '
    "blocking without embeddings, or set splink_blocking_config.allow_sql_only_blocking "
    "to true to accept exact matches only. With an embedder deployed (the default "
    "Lodge M2 Model Asset or a project embedder), creating or updating the contract "
    "adds the embedding_ann lane automatically."
)

# Cosine distance past which the ANN lane stops discriminating: true
# dups cluster at <=~0.24, genuinely different entities sit at >=~0.53.
# A ceiling beyond this floods candidate generation with unrelated
# entities and inflates spurious-merge risk. Not rejected (a wide recall
# sweep can be intentional), but logged loudly so the misconfig that
# previously flooded candidates is never swallowed silently.
_EMBEDDING_MAX_DISTANCE_WARN_ABOVE = 0.6

# ``embedding_api_key_env`` names an env var whose VALUE is sent as a
# credential to ``embedding_base_url``. Unconstrained, that pair is an
# env-secret exfiltration sink: an admin-writable contract could name
# LODGE_DATABASE_URL (or any signing key) and receive it at an
# attacker-controlled endpoint. Constrain the name to API-key-shaped
# env vars so only provider credentials can ever be forwarded.
_EMBEDDING_API_KEY_ENV_RE = re.compile(r"[A-Z][A-Z0-9_]{0,62}_API_KEY")


def validate_blocking_config(blocking_config: dict | None) -> None:
    """Validate a contract's blocking config before it is persisted.

    Fails fast on the misconfigurations the candidate path would
    otherwise silently degrade on: an ``embedding_ann`` rule with no
    ``embedding_model_version``, or an out-of-range top-k / distance.
    A project that does not use ANN blocking is unaffected.
    """

    if not blocking_config:
        return
    rules = blocking_config.get("blocking_rules") or []
    if not isinstance(rules, list):
        raise InvalidResolutionContractError("blocking_rules must be a list")
    unknown = [r for r in rules if r not in _KNOWN_BLOCKING_RULES]
    if unknown:
        raise InvalidResolutionContractError(
            f"unknown blocking rule(s): {', '.join(map(str, unknown))}"
        )
    allow_sql_only = blocking_config.get("allow_sql_only_blocking")
    if allow_sql_only is not None and not isinstance(allow_sql_only, bool):
        raise InvalidResolutionContractError("allow_sql_only_blocking must be a boolean")
    shards = blocking_config.get("blocking_shards")
    if shards is not None and not (isinstance(shards, int) and 1 <= shards <= 256):
        raise InvalidResolutionContractError("blocking_shards must be an integer in [1, 256]")
    validate_name_trigram_settings(blocking_config)
    validate_name_abbreviation_settings(blocking_config)
    if "embedding_ann" not in rules:
        return
    # The local provider is the Lodge-AI in-house encoder; reject at
    # persist time on Business so the misconfig surfaces in the admin
    # API instead of at the next resolution run. Uses the same
    # provider-defaulting as the load path (omitted -> local).
    embedding_provider = effective_embedding_provider(blocking_config)
    lodge_provider = embedding_provider in {LOCAL_PROVIDER, MODEL_ASSET_PROVIDER}
    if lodge_provider and not lodge_ai_scoring_entitled():
        raise InvalidResolutionContractError(LODGE_AI_DISABLED_DETAIL)
    if embedding_provider == MODEL_ASSET_PROVIDER:
        import uuid

        for key in (
            "embedding_project_id",
            "embedding_model_asset_id",
            "embedding_model_version_id",
            "embedding_deployment_id",
        ):
            try:
                uuid.UUID(str(blocking_config.get(key) or ""))
            except ValueError as exc:
                raise InvalidResolutionContractError(
                    f"{key} must identify the governed Lodge M2 deployment"
                ) from exc
    if not str(blocking_config.get("embedding_model_version") or "").strip():
        raise InvalidResolutionContractError(
            "embedding_ann blocking requires a non-empty embedding_model_version "
            "(the served encoder version that wrote entity_embeddings)"
        )
    artifact_sha256 = blocking_config.get("embedding_artifact_sha256")
    if artifact_sha256 is not None and (
        not isinstance(artifact_sha256, str)
        or len(artifact_sha256) != 64
        or any(character not in "0123456789abcdef" for character in artifact_sha256.lower())
    ):
        raise InvalidResolutionContractError(
            "embedding_artifact_sha256 must be a 64-character hexadecimal SHA-256"
        )
    top_k = blocking_config.get("embedding_top_k")
    if top_k is not None and not (isinstance(top_k, int) and 1 <= top_k <= 2000):
        raise InvalidResolutionContractError("embedding_top_k must be an integer in [1, 2000]")
    reservoir_ceiling = blocking_config.get("embedding_reservoir_ceiling")
    if reservoir_ceiling is not None and not (
        isinstance(reservoir_ceiling, int)
        and not isinstance(reservoir_ceiling, bool)
        and 1 <= reservoir_ceiling <= 2000
    ):
        raise InvalidResolutionContractError(
            "embedding_reservoir_ceiling must be an integer in [1, 2000]"
        )
    if reservoir_ceiling is not None and top_k is not None and reservoir_ceiling < top_k:
        raise InvalidResolutionContractError(
            "embedding_reservoir_ceiling must be greater than or equal to embedding_top_k"
        )
    frontier_k = blocking_config.get("embedding_frontier_k")
    if frontier_k is not None and not (
        isinstance(frontier_k, int) and not isinstance(frontier_k, bool) and 1 <= frontier_k <= 2000
    ):
        raise InvalidResolutionContractError("embedding_frontier_k must be an integer in [1, 2000]")
    batch_size = blocking_config.get("embedding_batch_size")
    if batch_size is not None and not (
        isinstance(batch_size, int) and not isinstance(batch_size, bool) and 1 <= batch_size <= 1024
    ):
        raise InvalidResolutionContractError("embedding_batch_size must be an integer in [1, 1024]")
    request_concurrency = blocking_config.get("embedding_request_concurrency")
    if request_concurrency is not None and not (
        isinstance(request_concurrency, int)
        and not isinstance(request_concurrency, bool)
        and 1 <= request_concurrency <= 32
    ):
        raise InvalidResolutionContractError(
            "embedding_request_concurrency must be an integer in [1, 32]"
        )
    ann_backend = str(blocking_config.get("embedding_ann_backend") or "postgres").strip()
    if ann_backend not in {"postgres", "remote"}:
        raise InvalidResolutionContractError(
            "embedding_ann_backend must be either 'postgres' or 'remote'"
        )
    ann_batch_size = blocking_config.get("embedding_ann_batch_size")
    if ann_batch_size is not None and not (
        isinstance(ann_batch_size, int)
        and not isinstance(ann_batch_size, bool)
        and 1 <= ann_batch_size <= 4096
    ):
        raise InvalidResolutionContractError(
            "embedding_ann_batch_size must be an integer in [1, 4096]"
        )
    max_distance = blocking_config.get("embedding_max_distance")
    if max_distance is not None and not (
        isinstance(max_distance, (int, float)) and 0.0 <= float(max_distance) <= 1.0
    ):
        raise InvalidResolutionContractError(
            "embedding_max_distance must be a number in [0.0, 1.0]"
        )
    api_key_env = str(blocking_config.get("embedding_api_key_env") or "").strip()
    if api_key_env and not _EMBEDDING_API_KEY_ENV_RE.fullmatch(api_key_env):
        raise InvalidResolutionContractError(
            "embedding_api_key_env must name an UPPER_SNAKE env var ending in _API_KEY"
        )
    base_url = str(blocking_config.get("embedding_base_url") or "").strip()
    if ann_backend == "remote" and not base_url:
        raise InvalidResolutionContractError(
            "remote embedding_ann_backend requires embedding_base_url"
        )
    if base_url:
        # Same metadata-host guard as the OpenSearch URL setting: a
        # contract-writable URL must never point the embed client (and
        # its forwarded API key) at a cloud metadata service.
        from backend.core.clients.search import validate_opensearch_url

        ok, reason = validate_opensearch_url(base_url)
        if not ok:
            raise InvalidResolutionContractError(f"embedding_base_url rejected: {reason}")
    if max_distance is not None and float(max_distance) > _EMBEDDING_MAX_DISTANCE_WARN_ABOVE:
        logger.warning(
            "embedding_max_distance=%s for ANN blocking (model_version=%r) is far "
            "looser than the discriminating band (true dups <=~0.24, different "
            "entities >=~0.53); this floods candidate generation with unrelated "
            "entities and inflates spurious-merge risk. Confirm this wide recall "
            "sweep is intentional, otherwise tighten to <=%.2f.",
            max_distance,
            blocking_config.get("embedding_model_version"),
            _EMBEDDING_MAX_DISTANCE_WARN_ABOVE,
        )


def blocking_config_requires_semantic_lane(blocking_config: dict | None) -> bool:
    """True when a config would block on exact names only: no embedding_ann
    or name_trigram lane and no explicit ``allow_sql_only_blocking`` opt-out.
    The single invariant shared by the contract-layer guard and the run-time
    backstop."""
    config = blocking_config or {}
    rules = config.get("blocking_rules") or []
    if "embedding_ann" in rules or NAME_TRIGRAM_RULE in rules:
        return False
    return config.get("allow_sql_only_blocking") is not True


def ensure_semantic_blocking_lane(
    session,
    *,
    project_id=None,
    strategy: str,
    blocking_config: dict | None,
) -> dict:
    """Guarantee candidate-generating contracts carry the embedding_ann lane.

    SQL-only blocking (exact-normalized names + shared identifiers) silently
    starves recall: cross-system mentions of the same real-world entity with
    different naming conventions never become candidate pairs, so the scorer
    never sees them and resolution quietly under-merges. That failure mode is
    invisible in run output — the run "succeeds" with a fraction of the true
    workload — so it is banned at the contract layer instead of documented.

    For strategies that generate probabilistic candidates, this injects the
    ``embedding_ann`` lane from the deployment's configured embedder (the
    in-house ``LODGE_ENTITY_ENCODER_*`` override or the project's active
    embedder, exactly like default contracts). When neither is available a
    config that names the ``name_trigram`` lane is kept as the no-embedding
    fuzzy option; any other config is REJECTED loudly rather than persisted
    in a silently-degraded form. ``disabled`` / ``deterministic_only``
    strategies pass through untouched, as do configs that already carry the
    lane or the explicit ``allow_sql_only_blocking`` opt-out.
    """
    from backend.models.knowledge.identity_resolution import (
        RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
        RESOLUTION_STRATEGY_DISABLED,
    )

    # Imported lazily: entity_embedder pulls the embed-client stack, which
    # this validation-only module must not require at import time.
    from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
        default_entity_encoder_blocking_fields,
    )

    config = dict(blocking_config or {})
    if strategy in (RESOLUTION_STRATEGY_DISABLED, RESOLUTION_STRATEGY_DETERMINISTIC_ONLY):
        return config
    rules = list(config.get("blocking_rules") or [])
    if "embedding_ann" in rules or config.get("allow_sql_only_blocking") is True:
        # Lane already present, or the explicit auditable opt-out
        # (test fixtures, deliberate narrow sweeps). The ban is on
        # SILENT degradation, not on a config that states its intent
        # in greppable plaintext.
        return config
    encoder_fields = default_entity_encoder_blocking_fields(session, project_id=project_id)
    if encoder_fields.get("embedding_provider") == "lodge_model_asset":
        encoder_fields["embedding_project_id"] = str(project_id)
    if not encoder_fields:
        # name_trigram is the stated no-embedding fuzzy lane; anything else
        # would block on exact names only.
        if NAME_TRIGRAM_RULE in rules:
            return config
        raise InvalidResolutionContractError(SQL_ONLY_BLOCKING_ERROR)
    if not rules:
        rules = ["canonical_name_normalized", "weak_identifier"]
    rules.append("embedding_ann")
    config["blocking_rules"] = rules
    for key, value in encoder_fields.items():
        config.setdefault(key, value)
    return config
