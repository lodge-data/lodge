"""Keep ``llm_models`` current with what every provider actually offers.

One sync, run daily by the scheduler and on demand from Admin > Models:

1. Read each provider's own model list with Lodge's platform credentials.
   A provider that fails is recorded and skipped; the others continue.
2. Merge the public pricing catalogs (ai-model-directory, LiteLLM) and the
   curated seed, which is where prices come from for providers whose list
   has none. For a provider whose list was read, they only describe and
   price models that provider lists.
3. Apply each list: add new chat and embedding models, fill context and
   capabilities the provider states, re-enable a model the provider offers
   again, and disable (never delete) a model it no longer lists, unless a
   tenant policy, a setting or the platform agent is pinned to it.

A model added without a known price stays unusable for Lodge-paid AI
(admission refuses ``model_pricing_unknown``) and usable on a customer's own
key; Admin > Models shows it as needing pricing.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy import tuple_
from sqlmodel import Session, select

from backend.core.llm.catalog_pins import ModelRef, is_pinned, pinned_model_refs
from backend.core.llm.catalog_sources import CatalogModelSpec
from backend.core.llm.provider_listing_fetch import list_provider_models, provider_listable
from backend.core.llm.provider_listing_parse import ListedModel
from backend.core.llm.providers import PROVIDERS
from backend.core.llm.registry_catalog import _provider_allows_mode, refresh_model_catalog
from backend.core.llm.registry_constants import _MODEL_STRING_MAX_LEN
from backend.models.pipelines.llm_models import LLMModel, model_pricing_needed

logger = logging.getLogger(__name__)

#: ``provider -> listed models``; raises when the list cannot be read.
ListingSource = Callable[[str], list[ListedModel]]
#: Called as the sync advances: ``(phase, message, current, total)``.
ProgressHook = Callable[[str, str, int, int], None]

_LISTED_FIELDS = (
    "display_name",
    "context_window",
    "input_price_per_1m",
    "output_price_per_1m",
    "cached_input_price_per_1m",
    "supports_tools",
    "supports_vision",
    "supports_reasoning",
)


class CatalogSyncIncomplete(RuntimeError):
    """The sync applied what it could but a provider or every catalog failed."""


@dataclass
class _Changes:
    retired: list[str] = field(default_factory=list)
    relisted: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    pinned_unlisted: list[str] = field(default_factory=list)


def _ref(provider: str, model_id: str) -> str:
    return f"{provider}:{model_id}"


_AZURE_OPENAI_RESPONSES_PREFIXES = ("gpt-", "o1", "o3", "o4", "codex")


def _azure_uses_responses(listed: ListedModel) -> bool:
    """True for Azure-hosted OpenAI reasoning deployments (not DeepSeek/Llama/etc.)."""
    if not listed.supports_reasoning:
        return False
    base = (listed.base_model or listed.model_id).lower()
    return base.startswith(_AZURE_OPENAI_RESPONSES_PREFIXES)


def _default_client_type(provider: str, listed: ListedModel | None = None) -> str:
    # Azure Chat Completions refuses tools with reasoning on OpenAI GPT/o-series
    # deployments, so newly discovered OpenAI reasoning models use Responses at
    # /openai/v1, while non-OpenAI Azure AI Services models (e.g. DeepSeek) stay
    # on Chat Completions.
    if provider == "azure_openai" and listed is not None and _azure_uses_responses(listed):
        return "responses_websocket"
    spec = PROVIDERS.get(provider)
    return spec.client_type if spec is not None else "openai_compat"


def _enrich_azure_listed(
    listed: ListedModel, azure_base_metadata: dict[str, CatalogModelSpec]
) -> ListedModel:
    """Fill official Azure pricing and capabilities from the deployment's base model."""
    base_key = (listed.base_model or listed.model_id).lower()
    spec = azure_base_metadata.get(base_key)
    if spec is None:
        return listed
    azure_name = (
        spec.display_name
        if spec.display_name.endswith("(Azure)")
        else f"{spec.display_name} (Azure)"
    )[:_MODEL_STRING_MAX_LEN]
    return ListedModel(
        model_id=listed.model_id,
        mode=listed.mode or spec.mode,
        display_name=listed.display_name or azure_name,
        context_window=(
            listed.context_window if listed.context_window is not None else spec.context_window
        ),
        input_price_per_1m=(
            listed.input_price_per_1m
            if listed.input_price_per_1m is not None
            else spec.input_price_per_1m
        ),
        output_price_per_1m=(
            listed.output_price_per_1m
            if listed.output_price_per_1m is not None
            else spec.output_price_per_1m
        ),
        cached_input_price_per_1m=(
            listed.cached_input_price_per_1m
            if listed.cached_input_price_per_1m is not None
            else spec.cached_input_price_per_1m
        ),
        supports_tools=(
            listed.supports_tools if listed.supports_tools is not None else spec.supports_tools
        ),
        supports_vision=(
            listed.supports_vision if listed.supports_vision is not None else spec.supports_vision
        ),
        supports_reasoning=(
            listed.supports_reasoning
            if listed.supports_reasoning is not None
            else spec.supports_reasoning
        ),
        offered=listed.offered,
        base_model=listed.base_model,
    )


def _new_row(provider: str, listed: ListedModel) -> LLMModel:
    # Providers whose /models endpoint omits capability booleans (OpenAI,
    # Anthropic, Google, xAI, Mistral, DeepSeek, MiniMax, Azure) still serve
    # tool-capable chat models on Day 0 before public catalogs catch up.
    supports_tools = (
        listed.supports_tools if listed.supports_tools is not None else (listed.mode == "chat")
    )
    return LLMModel(
        provider=provider,
        model_id=listed.model_id,
        display_name=listed.display_name or listed.model_id,
        context_window=listed.context_window,
        input_price_per_1m=listed.input_price_per_1m,
        output_price_per_1m=listed.output_price_per_1m,
        cached_input_price_per_1m=listed.cached_input_price_per_1m,
        supports_tools=bool(supports_tools),
        supports_embedding=listed.mode == "embedding",
        supports_vision=bool(listed.supports_vision),
        supports_reasoning=bool(listed.supports_reasoning),
        client_type=_default_client_type(provider, listed),
        source="fetched",
        enabled=True,
    )


def _fill_from_listing(row: LLMModel, listed: ListedModel) -> bool:
    """Copy every field the provider states onto a non-manual row. True when any changed."""
    changed = False
    for name in _LISTED_FIELDS:
        value = getattr(listed, name)
        if value is not None and getattr(row, name) != value:
            setattr(row, name, value)
            changed = True
    if (
        row.provider == "azure_openai"
        and _azure_uses_responses(listed)
        and row.client_type == "openai_compat"
    ):
        row.client_type = "responses_websocket"
        changed = True
    if changed and row.source == "builtin":
        row.source = "fetched"
    return changed


def _apply_listing(
    session: Session,
    provider: str,
    listing: list[ListedModel],
    pins: set[ModelRef],
    now: datetime,
    changes: _Changes,
    *,
    azure_base_metadata: dict[str, CatalogModelSpec] | None = None,
) -> None:
    rows = {
        row.model_id: row
        for row in session.exec(select(LLMModel).where(LLMModel.provider == provider)).all()
    }
    listed_by_id = {
        model.model_id: (
            _enrich_azure_listed(model, azure_base_metadata)
            if provider == "azure_openai" and azure_base_metadata
            else model
        )
        for model in listing
    }
    for model_id, listed in listed_by_id.items():
        row = rows.get(model_id)
        if row is None:
            if listed.offered and listed.mode and _provider_allows_mode(provider, listed.mode):
                session.add(_new_row(provider, listed))
            continue
        if row.retired_at is not None:
            row.retired_at = None
            row.enabled = True
            changes.relisted.append(_ref(provider, model_id))
        if row.source != "manual" and _fill_from_listing(row, listed):
            changes.updated.append(_ref(provider, model_id))
        session.add(row)
    for model_id, row in rows.items():
        if model_id in listed_by_id or row.retired_at is not None or not row.enabled:
            continue
        if is_pinned(pins, provider, model_id):
            logger.warning(
                "Model catalog sync: %s no longer lists %s, kept enabled because it is pinned",
                provider,
                model_id,
            )
            changes.pinned_unlisted.append(_ref(provider, model_id))
            continue
        row.enabled = False
        row.retired_at = now
        session.add(row)
        changes.retired.append(_ref(provider, model_id))
    session.commit()


def _read_one(
    list_models: ListingSource, provider: str
) -> tuple[list[ListedModel], dict[str, Any]]:
    if not provider_listable(provider):
        return [], {"status": "not_configured"}
    try:
        listing = list_models(provider)
    except Exception as exc:
        logger.warning("Model catalog sync could not list %s: %s", provider, exc)
        return [], {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    if not listing:
        # An empty list is far likelier an upstream fault than a provider
        # with no models; retiring every row on it would be the outage.
        return [], {"status": "failed", "error": "the model list was empty"}
    return listing, {"status": "listed", "listed": len(listing)}


def _read_listings(
    list_models: ListingSource,
    progress: Optional[ProgressHook],
) -> tuple[dict[str, list[ListedModel]], dict[str, dict[str, Any]]]:
    """Read every provider at once: each is independent network I/O."""
    providers = list(PROVIDERS)
    listings: dict[str, list[ListedModel]] = {}
    outcomes: dict[str, dict[str, Any]] = {}
    if progress is not None:
        progress("listing", "Reading provider model lists", 0, len(providers))
    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        futures = {pool.submit(_read_one, list_models, name): name for name in providers}
        for done, future in enumerate(as_completed(futures), start=1):
            provider = futures[future]
            listing, outcomes[provider] = future.result()
            if listing:
                listings[provider] = listing
            if progress is not None:
                progress("listing", f"Read {provider} models", done, len(providers))
    return listings, {name: outcomes[name] for name in providers}


def _merge_catalogs(
    session: Session,
    listings: dict[str, list[ListedModel]],
    azure_base_metadata: dict[str, CatalogModelSpec],
) -> dict[str, Any]:
    listed_ids = {provider: {m.model_id for m in models} for provider, models in listings.items()}
    try:
        return refresh_model_catalog(
            session,
            listed_ids=listed_ids,
            azure_base_metadata=azure_base_metadata,
        )
    except Exception as exc:
        session.rollback()
        logger.exception("Public model catalogs failed during the catalog sync")
        return {"sources": [], "errors": [f"{type(exc).__name__}: {exc}"]}


def sync_model_catalog(
    session: Session,
    *,
    list_models: ListingSource = list_provider_models,
    progress: Optional[ProgressHook] = None,
) -> dict[str, Any]:
    """Run one full sync and return what changed, for the audit log and admin view.

    A provider or catalog failure does not raise here: everything that could
    be applied is applied and the failure is in the result. The caller records
    the result, then calls ``raise_if_incomplete``.
    """
    # The scheduler hands over a session with a transaction open. Close it
    # before the network phase so no connection sits idle in transaction
    # (Azure PG kills those after 60 s); the next statement begins a new one.
    session.commit()
    listings, outcomes = _read_listings(list_models, progress)
    before = set(session.exec(select(LLMModel.provider, LLMModel.model_id)).all())
    session.commit()  # the catalog merge starts with a network fetch
    if progress is not None:
        progress("pricing", "Merging public pricing catalogs", len(PROVIDERS), len(PROVIDERS))
    azure_base_metadata: dict[str, CatalogModelSpec] = {}
    catalogs = _merge_catalogs(session, listings, azure_base_metadata)
    pins = pinned_model_refs(session)
    now = datetime.now(timezone.utc)
    changes = _Changes()
    for provider, listing in listings.items():
        _apply_listing(
            session,
            provider,
            listing,
            pins,
            now,
            changes,
            azure_base_metadata=azure_base_metadata,
        )
    added_keys = set(session.exec(select(LLMModel.provider, LLMModel.model_id)).all()) - before
    added_rows = (
        session.exec(
            select(LLMModel).where(tuple_(LLMModel.provider, LLMModel.model_id).in_(added_keys))
        ).all()
        if added_keys
        else []
    )
    catalog_report = {
        "sources": catalogs.get("sources", []),
        "errors": catalogs.get("errors", []),
    }
    return {
        "providers": outcomes,
        "catalogs": catalog_report,
        "problems": _problems(outcomes, catalog_report),
        "added": sorted(_ref(row.provider, row.model_id) for row in added_rows),
        "pricing_needed": sorted(
            _ref(row.provider, row.model_id) for row in added_rows if model_pricing_needed(row)
        ),
        "updated": sorted(changes.updated),
        "retired": sorted(changes.retired),
        "relisted": sorted(changes.relisted),
        "pinned_unlisted": sorted(changes.pinned_unlisted),
    }


def _problems(outcomes: dict[str, dict[str, Any]], catalogs: dict[str, Any]) -> list[str]:
    """What makes a run incomplete: a configured provider failed, or every catalog did."""
    problems = [
        f"{provider}: {outcome['error']}"
        for provider, outcome in outcomes.items()
        if outcome["status"] == "failed"
    ]
    if not catalogs["sources"]:
        problems.extend(f"catalogs: {error}" for error in catalogs["errors"] or ["none loaded"])
    return problems


def raise_if_incomplete(result: dict[str, Any]) -> None:
    """Fail the run when the result lists any problem.

    Called after the result is recorded, so the scheduler marks the task
    failed and alerts while the admin view still shows what was applied.
    """
    if result["problems"]:
        raise CatalogSyncIncomplete("; ".join(result["problems"]))


__all__ = ["CatalogSyncIncomplete", "raise_if_incomplete", "sync_model_catalog"]
