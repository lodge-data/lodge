# OpenRouter

OpenRouter is a unified API gateway that gives you access to
Anthropic (Claude), Google (Gemini), Meta (Llama), and many other
model families through a single OpenAI-compatible API key. Use it
only for explicitly approved non-agent workloads or compatibility testing.

- Let operators pick from a wide model catalog without managing
  multiple API keys.
- Route through a provider that handles rate-limit retry and
  fallback for you.

## Getting an API key

1. Go to [OpenRouter keys](https://openrouter.ai/keys).
2. Sign in (or create an account).
3. Click **Create Key**. Name it `lodge`.
4. Copy the key (`sk-or-...`).

## Adding the key to Lodge

**Option A (admin panel)**: Go to **Admin → Providers**, find the
**OpenRouter** card, click **Edit**, paste the key, and save.

**Option B (.env)**:

```shell
LODGE_PROVIDER_OPENROUTER_API_KEY=sk-or-...
```

Then restart the API service.

## Model notes

After the key is set, go to **Admin → Models** and click
**Reload** to discover models. OpenRouter exposes hundreds of
models; enable only what you need:

| Purpose | Recommended model | Notes |
|---|---|---|
| Embedding | Use OpenAI's `text-embedding-3-small` directly | OpenRouter's embedding coverage is limited; it's cleaner to keep a separate OpenAI key for embeddings |

Do not set an OpenRouter chat model as the active Research Agent model under
the default Lodge policy.

## Billing

OpenRouter bills per token with a markup over the underlying
provider's price. See [OpenRouter models](https://openrouter.ai/models) for
per-model pricing. Add credits at
[OpenRouter credits](https://openrouter.ai/credits).

Lodge tracks per-user spend internally in **Admin → Model Usage**,
but the numbers come from token counting — OpenRouter's markup is
not reflected. For accurate billing, check OpenRouter's dashboard.

## Troubleshooting

**"No models available" after pasting the key.** Click **Reload**
on the Models page. OpenRouter's model list is dynamic; if
nothing shows, the key might be invalid — click **Test** on the
Providers page to check.

**Agent returns empty responses.** Some OpenRouter models require
a credit balance before they respond. Check
[OpenRouter credits](https://openrouter.ai/credits) and add funds.

**Slow responses.** OpenRouter routes through the cheapest
available backend by default. If latency matters, check whether
the model you picked has "high availability" variants on
OpenRouter's catalog.
