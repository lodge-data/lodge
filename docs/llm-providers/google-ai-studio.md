# Google AI Studio (Gemini)

Google AI Studio provides Gemini API keys for Google's developer
Gemini endpoint. Lodge can use Google's OpenAI-compatible endpoint
for embeddings and explicitly approved non-agent workloads.

Use this provider when:

- You want Gemini models directly from Google rather than through a
  gateway.
- You need Gemini embeddings for semantic search or ingestion.
- You already manage billing and API keys in Google AI Studio.

## Getting an API key

1. Go to [Google AI Studio API keys](https://aistudio.google.com/app/apikey).
2. Create or select a project.
3. Create an API key.
4. Copy the key. Google AI Studio keys usually start with `AIza`.

## Adding the key to Lodge

**Option A (admin panel)**: Go to **Admin -> Providers**, find the
**Google AI Studio (Gemini)** card, click **Edit**, paste the key,
and save.

**Option B (.env)**:

```shell
LODGE_PROVIDER_GOOGLE_AI_STUDIO_API_KEY=AIza...
```

Then restart the API service.

The default API base is:

```shell
LODGE_PROVIDER_GOOGLE_AI_STUDIO_API_BASE=https://generativelanguage.googleapis.com/v1beta/openai
```

## Supported models

After the key is set, go to **Admin -> Models** and click
**Refresh catalog** if the Gemini rows are not already present. Enable
one of:

| Purpose | Recommended model | Context | Notes |
|---|---|---|---|
| Embedding | `gemini-embedding-001` | 2,048 tokens | 3072-dimensional Gemini embedding model for ingestion and semantic search |

Do not set a Gemini chat model as the active Research Agent model under the
default Lodge policy. Set `gemini-embedding-001` as the embedding model if this
deployment should use Google AI Studio for ingestion and semantic search.

## Provider costs

Google charges per token on the Gemini API paid tier. Lodge seeds
standard paid-tier text pricing for the recommended chat models, but
Google pricing can change and Gemini requests that use grounding or
other add-on capabilities may incur additional provider-side charges.
Check [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)
for current rates.

## Troubleshooting

**Provider test fails with 401 or 403.** The API key is invalid, the
project is not enabled for Gemini API usage, or billing/account access
needs attention in Google AI Studio. Generate a new key and retest the
provider.

**Model catalog is empty after Refresh catalog.** Click **Test** on
the Providers page first. If Test succeeds, add the model manually in
**Admin -> Models -> Add custom** using provider `google_ai_studio`
and the model ID from Google's model page.

**Document ingestion fails after switching chat to Gemini.** Confirm the Google
AI Studio provider key is configured, `gemini-embedding-001` is enabled in
**Admin -> Models**, and the embedding model in **Admin -> Config -> LLM
settings** points at that model. Chat and embedding are separate model choices.
