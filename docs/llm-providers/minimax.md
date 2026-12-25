# MiniMax

MiniMax offers large-context models (up to 1M tokens) with particular strength
in Chinese-language tasks. Use it only for explicitly approved non-agent
workloads or compatibility testing.

- Your document corpus is primarily in Chinese.
- You need a non-agent compatibility target for large-context Chinese-language
  corpora.

## Getting an API key

1. Go to [MiniMax Platform](https://platform.minimaxi.com/).
2. Create an account (or sign in).
3. Navigate to the API keys section and generate a key.
4. Copy the key.

## Adding the key to Lodge

**Option A (admin panel)**: Go to **Admin → Providers**, find
the **MiniMax** card, click **Edit**, paste the key, and save.

**Option B (.env)**:

```shell
LODGE_PROVIDER_MINIMAX_API_KEY=eyJ...
```

Then restart the API service.

## Recommended models

After the key is set, go to **Admin → Models** and click
**Reload**. Enable:

| Purpose | Recommended model | Context | Notes |
|---|---|---|---|
| Embedding | Use OpenAI's `text-embedding-3-small` | — | MiniMax's embedding models are not yet broadly available via the OpenAI-compatible API |

Do not set a MiniMax chat model as the active Research Agent model under the
default Lodge policy.

## Billing

MiniMax bills per token. See their pricing page for current rates.
The models are generally cheaper per token than OpenAI GPT-4o
class models, especially for the large-context variants.

## Custom API base

The default API base is `https://api.minimaxi.chat/v1`. This is
correct for most deployments. If you need to route through a
proxy:

```shell
LODGE_PROVIDER_MINIMAX_API_BASE=https://your-proxy.example.com/v1
```

## Troubleshooting

**"Connection refused" or timeout.** MiniMax's API servers are
hosted in China with CDN presence globally. If you are on a
network that blocks Chinese endpoints, you may need a proxy.

**Model catalog is empty after Reload.** The key may be invalid
or the account may need activation. Click **Test** on the
Providers page. If it fails, regenerate the key on MiniMax's
platform.
