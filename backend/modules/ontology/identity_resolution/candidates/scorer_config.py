"""M3 scorer configuration, availability, and served-contract validation.

Split out of ``scoring_backends.py``: config resolution (contract/env
precedence) and remote-metadata validation, as distinct from the hot
remote-scoring request path (``_score_pairs_remote`` /
``run_learned_pair_scores``, which stay in ``scoring_backends.py`` because
tests monkeypatch them there directly).
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.config import settings
from backend.core.enterprise_hooks import lodge_ai_scoring_entitled
from backend.modules.ontology.identity_resolution.candidates.env_helpers import (
    _positive_int_env,
)
from backend.modules.ontology.identity_resolution.outcomes import RESOLUTION_OUTCOMES
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
)
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError


def adjudicator_available(session: Any) -> bool:
    """Whether a probabilistic run has an adjudicator: the served M3 reranker, or an
    LLM judge this context can actually call (see ``llm_judge_available``). The
    resolution preflight uses this to choose between the judge and human review.
    The scoring layer owns the agent-availability detail; callers stay agnostic."""

    if learned_scorer_remote_url():
        return True
    from backend.modules.ontology.identity_resolution.candidates.llm_judge_dispatch import (
        llm_judge_available,
    )

    return llm_judge_available(session)


LEARNED_SCORER_MODEL_ENV = "LODGE_LEARNED_SCORER_MODEL"
# When set, pairs are adjudicated by POSTing to the GPU-served multi-outcome
# reranker endpoint; the resolver host loads no model. Unset -> M3 is not served
# and the LLM judge stands in.
LEARNED_SCORER_URL_ENV = "LODGE_LEARNED_SCORER_URL"
LEARNED_SCORER_TOKEN_ENV = "LODGE_LEARNED_SCORER_TOKEN"
# Render shape the served model expects (1 = base, 2/3 = + context summary).
# A model trained on a render MUST be served with the same version.
LEARNED_SCORER_RENDER_VERSION_ENV = "LODGE_LEARNED_SCORER_RENDER_VERSION"
LEARNED_SCORER_CONCURRENCY_ENV = "LODGE_LEARNED_SCORER_CONCURRENCY"
LEARNED_SCORER_BATCH_SIZE_ENV = "LODGE_LEARNED_SCORER_BATCH_SIZE"
LEARNED_SCORER_PROGRESS_LOG_ENV = "LODGE_LEARNED_SCORER_PROGRESS_LOG"
_DEFAULT_REMOTE_CONCURRENCY = 8
_DEFAULT_REMOTE_BATCH_SIZE = 256


def _contract_or_env(contract: Any, metadata_key: str, env_var: str) -> str:
    """Config value from contract metadata, falling back to an env var.

    The shared contract-then-env precedence for the per-contract learned-scorer
    settings (model path, render version). Returns a stripped string, "" if
    unset, so callers add only their own normalization.
    """

    raw = ""
    if contract is not None:
        raw = str((getattr(contract, "metadata_json", None) or {}).get(metadata_key) or "")
    if not raw:
        raw = os.environ.get(env_var, "")
    return raw.strip()


def learned_scorer_model_path(contract: Any = None) -> str | None:
    """Per-contract model path, falling back to the deployment env var.

    Unset (the default everywhere) keeps the learned backend off and the
    generic scorers in charge; promotion is a config flip, not a deploy.
    """

    value = _contract_or_env(contract, "learned_scorer_model_path", LEARNED_SCORER_MODEL_ENV)
    if not value and contract is not None:
        value = str(
            (getattr(contract, "metadata_json", None) or {}).get("learned_scorer_served_model_id")
            or ""
        ).strip()
    return value or None


def learned_scorer_served_model_id(contract: Any = None) -> str | None:
    """Stable served identity pinned by a selected Lodge Model Asset.

    New contracts store the Model Asset separately from the runtime model ID.
    Older contracts continue to resolve through ``learned_scorer_model_path``
    until they are edited in the workbench.
    """

    if contract is not None:
        value = str(
            (getattr(contract, "metadata_json", None) or {}).get("learned_scorer_served_model_id")
            or ""
        ).strip()
        if value:
            return value
    path_value = learned_scorer_model_path(contract)
    if not path_value:
        return None
    path = Path(path_value)
    return path.parent.name if path.name == "output" else path.name


def learned_scorer_render_version(contract: Any = None) -> int:
    """Render shape the configured model expects: 1, 2, 3, 4, 5, 6, or 7.

    Per-contract (``metadata_json.learned_scorer_render_version``) with an env
    fallback, mirroring ``learned_scorer_model_path``. Defaults to 1 so the live
    champion keeps the shape it was trained on; promotion of a v2/v3 model is a
    config flip alongside its model path. Unlike the serving URL this is safe as
    a contract field: it only selects a rendering, it is not a network sink.

    A model MUST be served with the render version it was trained on. The
    in-process path enforces this in ``run_learned_pair_scores`` by comparing the
    model's ``reranker_meta`` to the resolved version and refusing to score on a
    mismatch; the remote path validates the served metadata before scoring.
    """

    raw = _contract_or_env(
        contract, "learned_scorer_render_version", LEARNED_SCORER_RENDER_VERSION_ENV
    )
    try:
        version = int(raw)
    except ValueError:
        return 1
    return version if version in (1, 2, 3, 4, 5, 6, 7) else 1


def learned_scorer_remote_url() -> str | None:
    """Operator-pinned GPU reranker endpoint, or ``None`` when M3 is not served.

    Deliberately env-only, never a contract-metadata field: the resolver POSTs
    entity records to this URL, so a contract-writable endpoint would be an
    exfiltration/SSRF sink. Serving location stays a deployment concern. (The
    model path is now only a cache-identity tag -- nothing is loaded in-process.)

    This legacy deployment-wide endpoint remains Enterprise-only. A project can
    select an M3 publication through the governed model workspace on any plan.
    """

    url = os.environ.get(LEARNED_SCORER_URL_ENV, "").strip()
    if not url or not lodge_ai_scoring_entitled():
        return None
    return url


@lru_cache(maxsize=1)
def _azure_scorer_credential() -> Any:
    from azure.identity import DefaultAzureCredential

    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def _remote_scorer_headers(url: str | None = None) -> dict[str, str]:
    headers = {"User-Agent": "lodge-resolver"}
    hostname = urlparse(str(url or "")).hostname or ""
    if hostname.casefold().endswith(".azurecontainerapps.io"):
        audience = settings.model_serving_auth_audience.strip().rstrip("/")
        if not audience:
            raise AdjudicatorFailedError("governed Azure scorer authentication is not configured")
        access_token = _azure_scorer_credential().get_token(f"{audience}/.default")
        headers["Authorization"] = f"Bearer {access_token.token}"
    else:
        token = os.environ.get(LEARNED_SCORER_TOKEN_ENV, "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def remote_scorer_metadata(url: str) -> dict[str, Any]:
    """Load current authenticated scorer metadata and fail closed on drift/outage.

    Runtime metadata participates in durable checkpoint identity. Do not cache it
    across runs: a managed scorer can restart at the same URL with corrected
    effective config or package versions, and stale metadata would then reuse
    scores produced under different model semantics.
    """

    import httpx

    try:
        response = httpx.get(
            url.rstrip("/") + "/meta",
            timeout=10.0,
            headers=_remote_scorer_headers(url),
        )
        response.raise_for_status()
        payload = response.json()
    except ResolutionRunLeaseLost:
        raise
    except Exception as exc:
        raise AdjudicatorFailedError(
            f"configured M3 scorer metadata is unavailable at {url}; holding the run"
        ) from exc
    if not isinstance(payload, dict):
        raise AdjudicatorFailedError("configured M3 scorer returned malformed metadata")
    return payload


def validate_remote_scorer_contract(url: str, contract: Any) -> dict[str, Any]:
    """Verify the serving artifact matches the contract's model/render pins."""

    metadata = remote_scorer_metadata(url)
    return validate_scorer_metadata(metadata, contract)


def validate_scorer_metadata(metadata: dict[str, Any], contract: Any) -> dict[str, Any]:
    """Verify model/render pins and calibrated gates for live or immutable metadata."""
    expected_model_id = learned_scorer_served_model_id(contract)
    if expected_model_id:
        if metadata.get("model_id") != expected_model_id:
            raise AdjudicatorFailedError(
                "configured M3 scorer model mismatch: "
                f"expected {expected_model_id}, served {metadata.get('model_id')}"
            )
    expected_render = learned_scorer_render_version(contract)
    if int(metadata.get("render_version") or 0) != expected_render:
        raise AdjudicatorFailedError(
            "configured M3 scorer render mismatch: "
            f"expected v{expected_render}, served v{metadata.get('render_version')}"
        )
    contract_meta = getattr(contract, "metadata_json", None) or {}
    for contract_key, served_key in (
        ("learned_scorer_prompt_contract", "prompt_contract"),
        ("learned_scorer_meta_sha256", "model_meta_sha256"),
    ):
        expected = str(contract_meta.get(contract_key) or "").strip()
        if expected and str(metadata.get(served_key) or "") != expected:
            raise AdjudicatorFailedError(
                f"configured M3 scorer {served_key} mismatch: expected {expected}, "
                f"served {metadata.get(served_key)}"
            )
    thresholds = metadata.get("outcome_auto_thresholds")
    if not isinstance(thresholds, dict) or not thresholds:
        raise AdjudicatorFailedError(
            "configured M3 scorer has no calibrated outcome_auto_thresholds"
        )
    normalized: dict[str, float] = {}
    for outcome, value in thresholds.items():
        try:
            threshold = float(value)
        except (TypeError, ValueError) as exc:
            raise AdjudicatorFailedError(
                "configured M3 scorer has invalid calibrated thresholds"
            ) from exc
        if (
            outcome not in RESOLUTION_OUTCOMES
            or isinstance(value, bool)
            or not 0.0 <= threshold <= 1.0
        ):
            raise AdjudicatorFailedError("configured M3 scorer has invalid calibrated thresholds")
        normalized[outcome] = threshold
    return {**metadata, "outcome_auto_thresholds": normalized}


def remote_scorer_outcome_thresholds(url: str) -> dict[str, float] | None:
    """The served model's per-outcome auto-gate thresholds, or ``None``.

    Each promoted model carries its own calibrated operating points
    (``outcome_auto_thresholds`` in its ``reranker_meta``, one threshold per
    decisive outcome at the precision bar). The server exposes the meta at
    ``GET /meta``; a model without thresholds, an older server without the
    endpoint. Metadata transport and contract drift fail closed before scoring;
    malformed individual threshold entries are ignored.
    """

    raw = remote_scorer_metadata(url).get("outcome_auto_thresholds") or {}
    thresholds: dict[str, float] = {}
    for outcome, value in raw.items():
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            continue
        if outcome in RESOLUTION_OUTCOMES and 0.0 <= parsed <= 1.0:
            thresholds[outcome] = parsed
    return thresholds or None


def _remote_scorer_concurrency() -> int:
    """Number of remote scorer batches to keep in flight at once (env-tunable).

    The GPU server processes requests in a threadpool, so overlapping batches
    keep it fed instead of idling for a full tunnel round-trip between each
    sequential POST -- the throughput wall at entity scale.
    """

    return _positive_int_env(LEARNED_SCORER_CONCURRENCY_ENV, _DEFAULT_REMOTE_CONCURRENCY)


def _remote_scorer_batch_size(default: int = _DEFAULT_REMOTE_BATCH_SIZE) -> int:
    """Remote scorer request batch size.

    The 4B reranker at 8k context can OOM even large GPUs at the historical
    256-pair default, so demo/serving deployments need an env-level throttle
    without changing resolution semantics.
    """

    return _positive_int_env(LEARNED_SCORER_BATCH_SIZE_ENV, default)
