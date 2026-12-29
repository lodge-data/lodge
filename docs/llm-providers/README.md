# LLM providers

Lodge needs two model paths to function:

1. **A chat model** — used by the Research Agent, the entity
   extraction pipeline, and the deduplication agent.
2. **An embedding model** — used to vectorize document chunks so
   the agent can do semantic search.

Generative agent work (the Research Agent, tool planning and execution,
summaries, reviews, and research reasoning) runs on the deployment's
configured agent provider. Additional providers remain configurable for
provider inventory, compatibility testing, embeddings, and non-agent use
cases. Embeddings are selected through the model registry; OpenAI
`text-embedding-3-*` and Google AI Studio `gemini-embedding-001` are the
built-in embedding paths.

## Available providers

| Provider | Display name | Default API base | Guide |
|---|---|---|---|
| `openai` | OpenAI | `https://api.openai.com/v1` | [openai.md](openai.md) |
| `anthropic` | Anthropic | `https://api.anthropic.com/v1` | *(API key in Admin → Providers)* |
| `google_ai_studio` | Google AI Studio (Gemini) | `https://generativelanguage.googleapis.com/v1beta/openai` | [google-ai-studio.md](google-ai-studio.md) |
| `xai` | xAI (Grok) | `https://api.x.ai/v1` | *(API key in Admin → Providers)* |
| `mistral` | Mistral | `https://api.mistral.ai/v1` | *(API key in Admin → Providers)* |
| `deepseek` | DeepSeek | `https://api.deepseek.com/v1` | *(API key in Admin → Providers)* |
| `openrouter` | OpenRouter | `https://openrouter.ai/api/v1` | [openrouter.md](openrouter.md) |
| `minimax` | MiniMax | `https://api.minimaxi.chat/v1` | [minimax.md](minimax.md) |
| `azure_openai` | Azure OpenAI | *(your resource's `/openai/v1` endpoint)* | [azure-openai.md](azure-openai.md) |
| `custom` | Custom OpenAI-compatible | *(you set this)* | [custom-openai-compat.md](custom-openai-compat.md) |

Some deployments also use a subscription-login provider lane that
authenticates with a local provider login instead of an Admin → Providers
API-key card. The ChatGPT (Codex login) lane is available only to authenticated
system administrators outside tenant scope. Customer users, tenant admins,
service accounts, and unattended work without a system-admin principal cannot
use it. Customers must use an API-key provider; choosing Codex in an old setting
does not bypass this restriction. An expired or unavailable login stops that lane rather than
silently switching to another generative provider. Web search separately defaults to DDGS, with SearXNG available per deployment
or per agent call. `mode: news` searches the Google News and Bing News feeds
(or SearXNG's news category) and returns each article's date and publisher,
and `recency` keeps only results from the last day, week, month or year. An
organization that wants a paid index stores its own Exa API key as the
`web_search.exa_api_key` tenant secret; its agents then search Exa first, at
that organization's cost, and fall back to the free default for any query
Exa cannot answer. Codex is used for generative models, not web discovery. Search returns
the endpoint's structured URLs, titles, and snippets; Lodge does not inject
domain-specific query rewrites or parse generated prose.
The agent-facing `web_search` capability accepts one query or a concurrent
batch of up to eight queries with a shared per-query result limit. Batched
results retain each query's rank, merge duplicate URLs, and preserve partial
provider failures so the agent can inspect evidence and issue a refined round.

Ontology extraction does not send a Lodge-defined output-token limit.
Extraction uses the versioned JSON schema, and any provider-side output
cutoff, incomplete JSON object, or failed document chunk fails the projection
instead of persisting a partial ontology as complete.

## Configuring a provider in Lodge

All provider configuration happens in **Admin → Providers**.

Each card shows:

- **Status badge** — `CONFIGURED` (green) means the API key is
  set. `NEEDS CREDENTIALS` (orange) means you still need to paste
  a key.
- **api key** — masked, showing only the last 4 characters.
- **api base** — the endpoint URL. Pre-populated for known
  providers; blank for the Custom provider until you set it.
- **Test button** — hits the provider's `/v1/models` endpoint to
  verify the key works and the endpoint is reachable.

After configuring at least one provider, go to **Admin → Models**
to see the model catalog.

Models are discovered automatically from the provider's
`/v1/models` endpoint when you click **Reload**. **Refresh catalog**
pulls current model metadata and pricing from public catalogs for
Lodge-vetted providers. Each model row shows context window, pricing,
capabilities (tools, embedding), and source (builtin, fetched, or
manually added).

Catalog sync runs every 6 hours (and on demand from **Admin → Models**) by
combining each configured provider's live model list (plus OpenRouter's public
model list) with `models.dev`, `ai-model-directory`, and LiteLLM in priority
order. External catalogs can add model rows and fill missing prices or
capabilities, but they cannot add a new callable provider, API base, or
credential slot without a Lodge code change.

Agent transport follows declared provider/model capability. Providers with
native Responses support use one persistent streaming connection, append only
new tool-round items, preserve encrypted reasoning items, and request
provider-side compaction as the model context window fills. Reasoning-capable
requests use the model catalog's default effort per model. If the streaming
connection cannot be established before output starts, Lodge uses the
provider's Chat Completions-compatible path for that run; other
OpenAI-compatible providers stay on the compatibility path unless their model
registry entry explicitly declares native Responses support.

### Setting a key via .env

Provider API keys can also be set in the deployment's `.env` file:

```shell
# OpenAI
LODGE_PROVIDER_OPENAI_API_KEY=sk-...

# Anthropic
LODGE_PROVIDER_ANTHROPIC_API_KEY=sk-ant-...

# Google AI Studio / Gemini API
LODGE_PROVIDER_GOOGLE_AI_STUDIO_API_KEY=AIza...

# xAI (Grok)
LODGE_PROVIDER_XAI_API_KEY=xai-...

# Mistral
LODGE_PROVIDER_MISTRAL_API_KEY=...

# DeepSeek
LODGE_PROVIDER_DEEPSEEK_API_KEY=sk-...

# OpenRouter
LODGE_PROVIDER_OPENROUTER_API_KEY=sk-or-...

# MiniMax
LODGE_PROVIDER_MINIMAX_API_KEY=eyJ...

# Azure OpenAI
LODGE_PROVIDER_AZURE_OPENAI_API_KEY=<resource key>
LODGE_PROVIDER_AZURE_OPENAI_API_BASE=https://<resource>.openai.azure.com/openai/v1

# Custom
LODGE_PROVIDER_CUSTOM_API_KEY=<your key>
LODGE_PROVIDER_CUSTOM_API_BASE=https://your-endpoint/v1
```

Restart the API service after editing `.env`.

Keys set via `.env` show up in the admin panel's Providers page.
Keys set via the admin panel are persisted in the database and
survive container restarts without touching `.env`.

### Picking the active model

The Research Agent, the entity extraction pipeline, and the
embedding pipeline each consume a model reference. The admin panel
lets you pick these in **Admin → Config** under the **LLM
settings** section:

- **Agent model** — the chat model the research agent uses. Pick a
  tool-capable model from the deployment's agent provider.
- **Embedding model** — the embedding model used for semantic
  search. Use OpenAI `text-embedding-3-small` / `text-embedding-3-large`
  or Google AI Studio `gemini-embedding-001`.

If no chat model is enabled, the agent says "no model configured"
when you try to ask a question. If no embedding model is enabled,
semantic search answers `409 ai_not_configured` (see
[errors](../api/errors.md)) and uploaded documents are kept but wait
to be indexed. Fix by enabling at least one chat model and one
embedding model in **Admin → Models**. A model enabled while Lodge is
running is used on the next request, with no restart, and documents
uploaded while none was connected are indexed within a few minutes.

### Organizations that bring their own AI

An organization whose AI funding policy sets `mode: "customer_only"` runs every
model call on its own keys: chat, the agent, extraction, the matching judge,
embeddings, Firecrawl structured extraction and paid web search. Lodge's
platform keys, dedicated funding keys, environment keys and the Codex login
are never used for it. Its administrators connect a chat model and a search
(embedding) model at **Admin → AI** (`/admin/ai`). Each key is tested with one
live call before it is saved, and the endpoint must be https and pass the
provider address check.

The search model must produce 1536-dimension vectors: OpenAI or Azure OpenAI
`text-embedding-3-small` / `text-embedding-3-large`, or Google
`gemini-embedding-001`. Once the organization has embedded anything with it, the
model is fixed; the key can still be replaced. Until both models are
connected, AI work answers `409 ai_not_configured` (see
[errors](../api/errors.md)). Documents uploaded before the search model is
connected wait to be indexed and are indexed within a few minutes of it.

## Cost considerations

Every ingested document costs LLM tokens (for extraction and
embedding). Every agent query costs tokens (for the chat model).
Lodge tracks spend per user in **Admin → Model Usage** and can
enforce per-user quotas.

Provider-side billing is entirely on you — Lodge passes
through the API key and the provider bills you directly.
