# LLM models (admin panel)

The Providers and Models pages work together: Providers is where
you paste API keys, Models is where you manage the model catalog.

For per-provider setup guides, see
[`llm-providers/`](../llm-providers/).

## Providers

Each card shows:
- **Provider name** + **status badge** (`CONFIGURED` or `NEEDS
  CREDENTIALS`)
- **api key** — masked, last 4 chars visible
- **api base** — pre-populated for known providers, blank for
  Custom
- **Test button** — hits `/v1/models` to verify the key

Click **Edit** on a card to change the API key or base URL.
Changes take effect immediately — no restart needed. Keys set via
the admin panel are persisted in the database; keys set via `.env`
are loaded at startup.

## Models

The Models page is a table of every known model across all
configured providers. Columns:

| Column | Description |
|---|---|
| Provider | Which provider this model belongs to |
| Model | Model ID + display name |
| Context | Context window size in tokens |
| Input $/1M | Cost per million input tokens |
| Output $/1M | Cost per million output tokens |
| Capabilities | `tools` (supports function calling), `vision` (accepts images), `embedding` |
| Source | `BUILTIN` (hardcoded), `FETCHED` (from the catalog sync), `MANUAL` (operator-added) |

Status badges next to the model ID: `AVAILABLE` (provider configured and
model enabled), `UNAVAILABLE`, `NO LONGER OFFERED` (the provider stopped
listing it and the sync disabled it), and `PRICING NEEDED` (no input/output
price is known, so Lodge-paid AI refuses it while a customer's own key can
still use it; set the prices with an edit to make it billable).

Model records also carry reasoning and transport capability. These fields let
the agent send reasoning parameters only to models that accept them and opt a
proven endpoint into native Responses transport without assuming that every
OpenAI-compatible server implements it.

### Key actions

- **Reload**: re-reads the table and the catalog sync status.
- **Sync catalog**: queues the catalog sync on a worker (the same
  run the scheduler starts every 6 hours). Progress shows in the
  status line under the toolbar; cancel it from Scheduled Tasks.

### Catalog sync

The status line under the toolbar shows when the catalog last synced
and what that run changed: models added, models that need pricing,
models no longer offered, models kept because a workload is pinned to
them, models offered again, and updated rows. Expand it for the model
names and any provider that could not be listed.

Each run:

1. Reads each provider's own model list: OpenAI, xAI, Mistral,
   DeepSeek, MiniMax and Custom `GET /models`, Anthropic paged
   `GET /v1/models`, Google AI Studio paged `models.list`, OpenRouter
   public `GET /api/v1/models` (always synced, with prices, context
   window and capabilities), the ChatGPT Codex login's model list, and
   the deployments of Lodge's Azure OpenAI resource. A keyed provider
   without platform credentials is skipped (OpenRouter's catalog is
   public and does not need a key), and one that fails is reported
   without stopping the others. Every request goes through the egress
   guard with the provider host allowlist and a deadline.
2. Merges all three public pricing catalogs (`models.dev`,
   `ai-model-directory`, and LiteLLM) in priority order plus the curated
   seed. Later catalogs fill missing models, prices, context windows, and
   capabilities without overwriting higher-priority metadata or manual
   edits. For a provider whose list was read they only describe and price
   models that provider lists; for Azure deployments they match official
   Azure pricing by base model.
3. Adds new chat and embedding models, fills context windows and
   capabilities the provider states, re-enables a model offered again,
   and disables a model the provider no longer lists. Rows are never
   deleted, because usage records name them. A model a tenant's AI
   funding policy includes or pins, a tenant or platform agent or
   embedding model, or the platform agent's default model is never
   disabled; it is reported instead. A row an operator disabled stays
   disabled, and manual edits are never overwritten.

A new model without a published price stays unusable for Lodge-paid
AI until an operator sets its prices. ChatGPT Codex models are the
subscription lane and are priced at zero like the curated Codex rows.

- **Add custom** — Manually add a model that isn't auto-discovered
  (e.g. a fine-tuned model, or a model from a provider that
  doesn't implement `/v1/models`).
- **Available only toggle** — Filter to models whose provider is
  configured. Hides models from providers without a key.
- **Provider filter** — Show only models from one provider.

### Enabling a model

Each model has an enabled/disabled state visible in the table.
Only enabled models appear in the Config dropdowns. Enable a
model by clicking its row and toggling the switch.

Workload-specific model selectors also filter by the capability the workload
requires. For example, a vision-extraction workload lists only enabled models
that support tools and image input.

### Setting the active model

After enabling models, go to **Admin → Config** to set which
model the agent and embedding pipeline actually use. See
[system-config.md](system-config.md).

The conversation composer also has a per-run model picker. It lists only
available models that support tools and marks the configured agent model as the
default. The picker does not expose provider credentials, pricing, tenant
metadata, or the wider admin model registry. A tenant plan with an included
model, including Lodge Free, sees only that model; request-level overrides and
policy-bound agent paths cannot escape the plan constraint.

Chat model selections retain both provider and model ID. OpenAI API models use
API credentials; ChatGPT Codex models use the deployment operator's subscription
login and are offered only to authenticated system administrators with an
available login. A transport label on an OpenAI model does not grant or require
Codex access.

The composer refreshes model availability when opened or when the window regains
focus, and removes unavailable saved choices. It sends `provider:model_id` as the
run's `model_id`; Config stores the same qualified value for `agent_model`.
Unqualified legacy values are accepted only when exactly one registered model
matches. Ambiguous, disabled, or unavailable choices require reselection; they do
not silently switch to another provider or the default model.
