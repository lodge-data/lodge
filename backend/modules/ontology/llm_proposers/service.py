"""LLM-backed proposer for tabular ontology mapping configs.

The deterministic rule-based proposer in ``tabular_mapping.py`` makes
defensible default choices for ``identity_columns``, ``name_column``,
``property_mappings``, and ``relationship_mappings``. Two cases where
the rules underperform:

* ``name_column``: the heuristic falls back to "first non-identity
  string column", which on time-series fact tables (CoinGecko, weather
  observations) used to pick a timestamp column. The timestamp
  pattern is now handled, but other domain-specific traps remain (e.g.
  picking ``sku`` over ``product_name``).
* ``entity_type``: derived purely from the table's display_name. For
  fact tables ("bitcoin_market_chart") this produces an entity_type
  that disagrees with the composite-identity model -- "bitcoin" the
  coin vs. "bitcoin_price_observation" the row.

Both are problems the rules can't solve without domain knowledge. An
LLM with the column schema + a handful of sample rows + the project's
existing entity-type names can reason about which row-level entity is
being represented and pick a coherent name + identity.

This module returns the same ``mapping_config`` shape as the rule
proposer's output. Callers fall back to the rules on any failure --
LLM unreachable, invalid JSON, missing required keys, schema mismatch.
The LLM is *strictly additive*: it never causes a worse outcome than
the rules alone, only better when it succeeds.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlmodel import Session

from backend.core.tables.storage.tiered_read import read_rows
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.llm_proposers.parsing import _parse_response_with_reason
from backend.modules.ontology.llm_proposers.prompt import _build_prompt
from backend.modules.ontology.llm_proposers.safety import (
    _scrub_secrets,
    _truncate_reason,
    _validate_base_url,
)
from backend.modules.ontology.llm_proposers.validation import (
    _validate_and_normalise_with_reason,
)

logger = logging.getLogger(__name__)


# Hard ceilings on the prompt payload. The LLM doesn't need every row
# to infer the entity shape -- five rows demonstrate type coherence
# without bloating the context. ``MAX_COLUMNS`` keeps wide-table
# prompts (one operator pasted a 200-column CRM dump once) under the
# token budget; the rule proposer handles the trailing columns just
# fine if the LLM truncation drops some.
_SAMPLE_ROW_LIMIT = 5


async def propose_mapping_via_llm(
    session: Session,
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
    existing_entity_types: list[str],
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Return ``(mapping_config, fallback_reason)``.

    Successful run: ``(dict, None)``. Failure: ``(None, reason)`` with
    a short human-readable reason that the API layer pipes into the
    proposal payload so the UI can render "AI fell back: <reason>"
    instead of silently downgrading to the rule proposer.

    Reason strings are intentionally short and operator-actionable:
    "no active LLM agent configured", "agent base_url rejected as
    loopback", "LLM returned non-JSON", "AI proposed identity column
    'usd_price' not in this table". Operators reading the dashboard
    should be able to fix the problem from the reason alone.

    Coroutine because every failure mode below either is or might
    be I/O-bound (model call, sample-row read). Calling from a sync
    site requires ``asyncio.run`` only if no event loop is already
    running -- inside FastAPI's ``async def`` handlers, just await.
    """
    try:
        agent = _get_agent(session)
    except _NoAgentError as exc:
        logger.info(
            "LLM proposer skipped: no active agent configured. Falling back to rule-based proposer."
        )
        return None, f"No active LLM agent configured ({exc})."

    try:
        _validate_base_url(agent.base_url)
    except ValueError as exc:
        logger.warning(
            "LLM proposer rejected agent base_url for datatable %s: %s. Falling back to rules.",
            datatable.id,
            exc,
        )
        return None, f"Agent base_url rejected: {exc}."

    try:
        sample = read_rows(session, datatable, limit=_SAMPLE_ROW_LIMIT)
    except Exception as exc:  # noqa: BLE001 -- read_rows can throw a wide set of errors
        logger.warning(
            "LLM proposer failed to read sample rows for datatable %s; "
            "falling back to rule proposer.",
            datatable.id,
            exc_info=True,
        )
        return None, f"Couldn't read sample rows for the prompt: {type(exc).__name__}."

    prompt = _build_prompt(
        datatable=datatable,
        profile=profile,
        sample=sample,
        existing_entity_types=existing_entity_types,
        sample_row_limit=_SAMPLE_ROW_LIMIT,
    )

    try:
        raw = await _complete(agent=agent, prompt=prompt)
    except Exception as exc:  # noqa: BLE001 -- network / SDK errors all fall back
        logger.warning(
            "LLM proposer call failed for datatable %s; falling back.",
            datatable.id,
            exc_info=True,
        )
        # Surface the exception class + a truncated message. Provider
        # SDK errors (httpx, openai-python) sometimes echo the request
        # URL with an api key in the querystring or include the
        # Authorization header in the body -- ``_scrub_secrets`` masks
        # those before the string lands in the JSONB column.
        exc_str = str(exc)
        message = exc_str.splitlines()[0] if exc_str else ""
        return None, _truncate_reason(
            _scrub_secrets(f"LLM call failed ({type(exc).__name__}): {message}")
        )

    parsed, parse_reason = _parse_response_with_reason(raw)
    if parsed is None:
        return None, parse_reason
    config, validate_reason = _validate_and_normalise_with_reason(parsed, profile=profile)
    if config is None:
        return None, validate_reason
    return config, None


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


class _NoAgentError(RuntimeError):
    pass


def _get_agent(session: Session):
    """Indirection so tests can monkeypatch this single seam."""
    from backend.core.llm.dispatch import get_active_agent

    try:
        return get_active_agent(session)
    except RuntimeError as exc:
        raise _NoAgentError(str(exc)) from exc


async def _complete(*, agent, prompt: str) -> str:
    """Send the prompt to the configured agent and return raw text.

    Uses AsyncOpenAI with the agent's credentials so providers that
    expose an OpenAI-compatible chat-completions endpoint (OpenAI,
    OpenRouter, MiniMax, Anthropic-via-proxy) all work uniformly.
    Requests JSON-mode where supported; the parser handles raw text
    too as a fallback for providers that don't honour the flag.
    """
    from backend.core.llm.client import make_async_chat_client

    client = make_async_chat_client(agent)
    response = await client.chat.completions.create(
        model=agent.model,
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.0,
        max_tokens=2048,
    )
    choice = response.choices[0]
    return choice.message.content or ""


__all__ = ["propose_mapping_via_llm"]
