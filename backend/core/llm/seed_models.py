"""Curated seed for the model registry.

Applied at first boot when the llm_models table is empty AND as a
supplement on every model catalog refresh so operators can pick up
models this repo knows about that upstream catalogs don't list yet.
Prices are hand-checked against the providers' public pricing pages and
may drift over time — the admin can hit "Refresh catalog" to pull the
latest public metadata, or edit any row manually (manual edits are
preserved across refreshes).

Coverage is intentionally narrow: a few popular options per supported
OpenAI-compatible provider, plus the embedding models we actually use.
"""

from __future__ import annotations

from typing import Any

SEED_MODELS: list[dict[str, Any]] = [
    # ---- OpenAI ----
    {
        # GPT-6 Luna (OpenAI, released 2026-09-22): the efficient GPT-6 tier,
        # half GPT-5.6's price. Same capability surface as GPT-5.6 Luna.
        "provider": "openai",
        "model_id": "gpt-6-luna",
        "display_name": "GPT-6 Luna",
        "context_window": 1_050_000,
        "input_price_per_1m": 0.10,
        "output_price_per_1m": 0.50,
        "cached_input_price_per_1m": 0.01,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "responses_websocket",
    },
    {
        "provider": "openai",
        "model_id": "gpt-5.6-luna",
        "display_name": "GPT-5.6 Luna",
        "context_window": 1_050_000,
        "input_price_per_1m": 0.20,
        "output_price_per_1m": 1.20,
        "cached_input_price_per_1m": 0.02,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "responses_websocket",
    },
    {
        "provider": "openai",
        "model_id": "gpt-4o",
        "display_name": "GPT-4o",
        "context_window": 128000,
        "input_price_per_1m": 2.50,
        "output_price_per_1m": 10.00,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
    },
    {
        "provider": "openai",
        "model_id": "gpt-4o-mini",
        "display_name": "GPT-4o mini",
        "context_window": 128000,
        "input_price_per_1m": 0.15,
        "output_price_per_1m": 0.60,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
    },
    {
        "provider": "openai",
        "model_id": "text-embedding-3-small",
        "display_name": "OpenAI text-embedding-3-small",
        "context_window": 8191,
        "input_price_per_1m": 0.02,
        "output_price_per_1m": 0.0,
        "supports_tools": False,
        "supports_embedding": True,
        "embedding_dimensions": 1536,
    },
    {
        "provider": "openai",
        "model_id": "text-embedding-3-large",
        "display_name": "OpenAI text-embedding-3-large",
        "context_window": 8191,
        "input_price_per_1m": 0.13,
        "output_price_per_1m": 0.0,
        "supports_tools": False,
        "supports_embedding": True,
        "embedding_dimensions": 3072,
    },
    # ---- Azure OpenAI ----
    {
        # GPT-6.1 Terra on Azure (released 2026-10-26), addressed by its
        # deployment name. Azure Global Standard prices for prompts under the
        # long-context threshold. Past it Azure bills input at 2x and output
        # at 1.5x, and the metering prices every token at these rates, so the
        # window stays at 272K (OpenAI's documented threshold; Azure's price
        # list names none) and compaction keeps each prompt at the short rate.
        # Chat Completions refuses tools with reasoning on this model, so it
        # runs on the Responses transport, which Azure serves at /openai/v1.
        "provider": "azure_openai",
        "model_id": "gpt-6.1-terra",
        "display_name": "GPT-6.1 Terra (Azure)",
        "context_window": 272_000,
        "input_price_per_1m": 1.00,
        "output_price_per_1m": 5.00,
        "cached_input_price_per_1m": 0.05,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "responses_websocket",
    },
    # ---- ChatGPT via local Codex login ----
    {
        # GPT-5.6 family (OpenAI, released 2026-07-09): Luna < Terra < Sol.
        # Sol is the flagship "best coding model" for agentic work; the bare
        # ``gpt-5.6`` alias routes to Sol. Served here via the ChatGPT login
        # (subscription, not metered), same as the other codex models.
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.6-sol",
        "display_name": "GPT-5.6 Sol (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.6-terra",
        "display_name": "GPT-5.6 Terra (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-6-luna",
        "display_name": "GPT-6 Luna (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.6-luna",
        "display_name": "GPT-5.6 Luna (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.5",
        "display_name": "GPT-5.5 (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.4",
        "display_name": "GPT-5.4 (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.4-mini",
        "display_name": "GPT-5.4 mini (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_vision": True,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.3-codex",
        "display_name": "GPT-5.3 Codex (ChatGPT)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    {
        "provider": "chatgpt_codex",
        "model_id": "gpt-5.3-codex-spark",
        "display_name": "GPT-5.3 Codex Spark (ChatGPT Pro)",
        "context_window": 400000,
        "input_price_per_1m": 0.0,
        "output_price_per_1m": 0.0,
        "supports_tools": True,
        "supports_embedding": False,
        "supports_reasoning": True,
        "client_type": "chatgpt_codex",
    },
    # ---- MiniMax ----
    # New variants ship here ahead of public catalogs catching up. Name the
    # fast tier "-highspeed" (MiniMax's current naming); older catalog data
    # spells it "-lightning" — don't use that for new rows.
    {
        "provider": "minimax",
        "model_id": "MiniMax-M1",
        "display_name": "MiniMax M1",
        "context_window": 1000000,
        # MiniMax pricing is tier-based; these are public-tier defaults.
        "input_price_per_1m": 0.20,
        "output_price_per_1m": 1.10,
        "supports_tools": True,
        "supports_embedding": False,
    },
    {
        "provider": "minimax",
        "model_id": "MiniMax-M2.7",
        "display_name": "MiniMax M2.7",
        "context_window": 1000000,
        # Priced to match the M2.5 family until MiniMax publishes an
        # official M2.7 rate and admins edit accordingly.
        "input_price_per_1m": 0.30,
        "output_price_per_1m": 1.20,
        "supports_tools": True,
        "supports_embedding": False,
    },
    {
        "provider": "minimax",
        "model_id": "MiniMax-M2.7-highspeed",
        "display_name": "MiniMax M2.7 (high-speed)",
        "context_window": 1000000,
        "input_price_per_1m": 0.30,
        "output_price_per_1m": 2.40,
        "supports_tools": True,
        "supports_embedding": False,
    },
    # ---- Google AI Studio (Gemini API via OpenAI-compatible endpoint) ----
    {
        "provider": "google_ai_studio",
        "model_id": "gemini-3.5-flash",
        "display_name": "Gemini 3.5 Flash",
        "context_window": 1048576,
        "input_price_per_1m": 1.50,
        "output_price_per_1m": 9.00,
        "cached_input_price_per_1m": 0.15,
        "supports_tools": True,
        "supports_vision": True,
        "supports_embedding": False,
    },
    {
        "provider": "google_ai_studio",
        "model_id": "gemini-embedding-001",
        "display_name": "Gemini Embedding 001",
        "context_window": 2048,
        "input_price_per_1m": 0.15,
        "output_price_per_1m": 0.0,
        "supports_tools": False,
        "supports_embedding": True,
        "embedding_dimensions": 3072,
    },
    {
        "provider": "google_ai_studio",
        "model_id": "gemini-3.1-flash-lite",
        "display_name": "Gemini 3.1 Flash-Lite",
        "context_window": 1048576,
        "input_price_per_1m": 0.25,
        "output_price_per_1m": 1.50,
        "supports_tools": True,
        "supports_embedding": False,
    },
    {
        "provider": "google_ai_studio",
        "model_id": "gemini-3.1-pro-preview",
        "display_name": "Gemini 3.1 Pro Preview",
        "context_window": 1048576,
        "input_price_per_1m": 2.00,
        "output_price_per_1m": 12.00,
        "cached_input_price_per_1m": 0.20,
        "supports_tools": True,
        "supports_embedding": False,
    },
    # ---- OpenRouter (gateway to Anthropic, Google, Mistral via OpenAI-compat API) ----
    {
        "provider": "openrouter",
        "model_id": "anthropic/claude-3-5-sonnet",
        "display_name": "Claude 3.5 Sonnet (via OpenRouter)",
        "context_window": 200000,
        "input_price_per_1m": 3.00,
        "output_price_per_1m": 15.00,
        "supports_tools": True,
        "supports_embedding": False,
    },
    {
        "provider": "openrouter",
        "model_id": "anthropic/claude-3-5-haiku",
        "display_name": "Claude 3.5 Haiku (via OpenRouter)",
        "context_window": 200000,
        "input_price_per_1m": 1.00,
        "output_price_per_1m": 5.00,
        "supports_tools": True,
        "supports_embedding": False,
    },
    {
        "provider": "openrouter",
        "model_id": "google/gemini-2.0-flash-exp",
        "display_name": "Gemini 2.0 Flash (via OpenRouter)",
        "context_window": 1000000,
        "input_price_per_1m": 0.10,
        "output_price_per_1m": 0.40,
        "supports_tools": True,
        "supports_embedding": False,
    },
    {
        "provider": "openrouter",
        "model_id": "mistralai/mistral-large",
        "display_name": "Mistral Large (via OpenRouter)",
        "context_window": 128000,
        "input_price_per_1m": 2.00,
        "output_price_per_1m": 6.00,
        "supports_tools": True,
        "supports_embedding": False,
    },
]
