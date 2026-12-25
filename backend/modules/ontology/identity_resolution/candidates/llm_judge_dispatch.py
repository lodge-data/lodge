"""LLM-judge adjudication: M3's stand-in / ambiguous-tail adjudicator.

Split out of ``scoring_backends.py``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.candidates.env_helpers import (
    _positive_int_env,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
)
from backend.modules.ontology.identity_resolution.types import (
    AdjudicatorFailedError,
    ResolutionRunCancelled,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )

logger = logging.getLogger(__name__)

# --- LLM component adjudicator for M3's ambiguous tail ---

# The model that judges entity-resolution pairs when the contract does not pin
# one with ``metadata_json.llm_judge_model``. It runs on an API-billed provider
# (``openai`` first) so a background resolution worker can use it; the ChatGPT
# Codex login serves it only where that login is available (a signed-in system
# administrator). When no provider can serve it, the judge falls back to the
# preferred Codex agent if one is available here and records the model that
# actually judged on every decision. A contract's explicit pin never falls back
# and holds the run instead.
RESOLUTION_JUDGE_DEFAULT_MODEL = "gpt-6-luna"

LLM_JUDGE_CONCURRENCY_ENV = "LODGE_LLM_JUDGE_CONCURRENCY"
_DEFAULT_LLM_JUDGE_CONCURRENCY = 8


def _rate_limit_errors() -> tuple[type[Exception], ...]:
    """The provider SDK's typed rate/quota-limit exceptions, when installed.

    Deferred so the scoring module keeps no hard dependency on the LLM client
    stack; without the SDK the typed check simply never matches and the
    packet failure is treated as a run hold.
    """

    try:
        from openai import RateLimitError
    except ImportError:  # pragma: no cover - openai ships with the backend
        return ()
    return (RateLimitError,)


def _llm_judge_concurrency() -> int:
    return _positive_int_env(LLM_JUDGE_CONCURRENCY_ENV, _DEFAULT_LLM_JUDGE_CONCURRENCY)


def _judge_agent(
    session: Any, required_model: str | None, *, enforce_spend_limits: bool = True
) -> Any | None:
    """The agent that judges: the pinned model, else the default model.

    ``None`` means nothing can judge here (no provider serves the model and no
    Codex agent is available, or the payer is over its spend limit), a
    deployment state the caller routes to review. Resolve it inside the run's
    tenant scope so that tenant's included-plan model and spend limits apply.
    """

    from backend.core.llm.dispatch import get_agent_for_model, get_preferred_codex_agent
    from backend.core.ops.spend_gate import SpendLimitExceededError

    model = required_model or RESOLUTION_JUDGE_DEFAULT_MODEL
    # Passed only when relaxed: an availability probe asks what is configured.
    probe: dict[str, Any] = {} if enforce_spend_limits else {"enforce_spend_limits": False}
    try:
        return get_agent_for_model(session, model, **probe)
    except SpendLimitExceededError:
        logger.warning("resolution judge refused by the spend limit; no pair is judged")
        return None
    except RuntimeError as exc:
        if required_model is not None:
            raise AdjudicatorFailedError(
                f"entity-resolution contract requires {required_model}, which is not "
                f"available ({exc}); holding the run"
            ) from exc
        unavailable = str(exc)
    try:
        agent = get_preferred_codex_agent(session, **probe)
    except (RuntimeError, SpendLimitExceededError) as exc:
        logger.warning("no agent can judge resolution pairs: %s; %s", unavailable, exc)
        return None
    logger.warning(
        "default resolution judge %s is unavailable (%s); judging with %s",
        model,
        unavailable,
        agent.model,
    )
    return agent


def llm_judge_available(session: Any) -> bool:
    """Whether the default judge can run in the current tenant and principal scope.

    Asks whether a judge is configured, not whether the caller may spend: the
    refusal belongs at the call that spends. A pinned contract model is checked
    when its run judges, where an unavailable pin holds the run.
    """

    return _judge_agent(session, None, enforce_spend_limits=False) is not None


class _JudgeCompletions:
    """Send each judge request as the run's tenant, shaped for its provider.

    The component judge calls from a thread pool, and pool threads do not
    inherit the run's context, so the tenant scope is entered per request: the
    funded client meters and limits spend by the ambient tenant, and without it
    an API-billed call would be admitted unmetered. On an OpenAI-protocol
    reasoning model the request carries the same reasoning effort the Codex
    transport applies to that model, so both providers judge alike.
    """

    def __init__(self, completions: Any, *, agent: Any, tenant_id: uuid.UUID | None) -> None:
        self._completions = completions
        self._agent = agent
        self._tenant_id = tenant_id

    def create(self, **kwargs: Any) -> Any:
        from backend.core.llm.chatgpt_codex_protocol import default_reasoning_effort
        from backend.core.middleware.tenant_context import tenant_scope

        if self._agent.provider in {"openai", "azure_openai"} and getattr(
            self._agent, "supports_reasoning", False
        ):
            kwargs.setdefault("reasoning_effort", default_reasoning_effort(self._agent.model))
        with tenant_scope(self._tenant_id):
            return self._completions.create(**kwargs)


def run_llm_judge_pair_scores(
    session: Any,
    *,
    entities: list[Entity],
    pair_keys: set[str],
    on_scored: Callable[[int], None] | None = None,
    required_model: str | None = None,
    checkpoint_store: "ResolutionCheckpointStore | None" = None,
    tenant_id: uuid.UUID | None = None,
) -> PairResolutionResult | None:
    """Adjudicate bounded connected-component packets with the judge model.

    ``tenant_id`` is the tenant the run belongs to; its plan, spend limits and
    metering apply to every judge request.
    """

    # Deferred imports: the LLM client stack is not a hard dep of the scoring module.
    from backend.core.llm.client import make_sync_chat_client
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.asset_graph.assets.document_entity_resolver import validate_llm_base_url

    with tenant_scope(tenant_id):
        agent = _judge_agent(session, required_model)
    if agent is None:
        # No agent configured at all: a legitimate deployment state; the
        # caller's preflight routes to review / hard-fails the run.
        logger.warning(
            "LLM judge requested but no agent is configured; the resolution run has no adjudicator",
        )
        return None
    try:
        validate_llm_base_url(agent.base_url, error_cls=ValueError)
        transport = make_sync_chat_client(agent, timeout=60.0)
    except Exception as exc:
        # An agent IS configured but its client cannot be built (revoked key,
        # bad base_url): the same configured-but-dead state as a failed M3
        # endpoint, and it HOLDS the run for the same reason - silently
        # routing the whole batch to review is the junk-queue failure mode.
        raise AdjudicatorFailedError(
            f"the configured LLM judge agent is unusable "
            f"({type(exc).__name__}); holding the run - fix the agent "
            "configuration, then re-run"
        ) from exc

    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=_JudgeCompletions(
                transport.chat.completions, agent=agent, tenant_id=tenant_id
            )
        )
    )
    from backend.modules.ontology.identity_resolution.candidates.component_judge import (
        adjudicate_component_packets,
    )

    try:
        judged = adjudicate_component_packets(
            client=client,
            model=agent.model,
            entities=entities,
            pair_keys=pair_keys,
            concurrency=_llm_judge_concurrency(),
            on_scored=on_scored,
            checkpoint_store=checkpoint_store,
        )
    except Exception as exc:
        if isinstance(
            exc,
            (AdjudicatorFailedError, ResolutionRunCancelled, ResolutionRunLeaseLost),
        ):
            raise
        if isinstance(exc, _rate_limit_errors()):
            raise AdjudicatorFailedError(
                "component judge hit the provider rate/quota limit (429); "
                "holding the run. Re-run once quota is restored."
            ) from exc
        raise AdjudicatorFailedError(
            f"component judge failed ({type(exc).__name__}); holding the run"
        ) from exc
    return PairResolutionResult(
        outcomes={key: replace(value, model=agent.model) for key, value in judged.outcomes.items()},
        scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
    )
