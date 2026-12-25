# OpenAI

OpenAI is the default provider. Most deployments start here.

For agent tool loops, Lodge uses the Responses WebSocket transport. A run
keeps one connection, sends only the new items after each tool result, retains
encrypted reasoning context, and asks OpenAI to compact at 90% of the selected
model's context window. If in-stream compaction has not occurred by that
threshold, Lodge calls the provider's standalone compact endpoint and carries
its complete opaque output into the next turn. Compaction failure preserves the
complete provider chain and context. Native sessions keep the same live socket
instead of checkpointing at the compatibility transport's cumulative-input
bound. Socket setup failure falls back to Chat
Completions for that run; a disconnect after model output has started fails
rather than silently replaying a potentially duplicated turn.

## Getting an API key

1. Go to [OpenAI API keys](https://platform.openai.com/api-keys).
2. Click **Create new secret key**. Name it `lodge` or
   similar.
3. Copy the key (`sk-...`). OpenAI shows it only once.

## Adding the key to Lodge

**Option A (admin panel)**: Go to **Admin → Providers**, find
the **OpenAI** card, click **Edit**, paste the key, and save.
The card should flip to `CONFIGURED`.

**Option B (.env)**:

```shell
LODGE_PROVIDER_OPENAI_API_KEY=sk-...
```

Then restart the API service.

## Recommended models

After the key is set, go to **Admin → Models** and click
**Reload** to fetch the current catalog. Then enable:

| Purpose | Recommended model | Why |
|---|---|---|
| Research Agent | A current tool-capable flagship model | Needs tools, vision, reasoning, and native Responses transport. |
| Embedding | `text-embedding-3-small` | Default. 1536 dimensions, good quality at low cost. `text-embedding-3-large` (3072 dims) is better but 6x more expensive per token. |

Set these as the active models in **Admin → Config → LLM
settings**.

## Billing and quotas

OpenAI bills per token and pricing changes independently of Lodge. See
[OpenAI pricing](https://openai.com/pricing) for current provider rates.
Lodge's **Admin → Model Usage** page records complete per-user usage. Lodge Free
uses a server-funded lifetime allowance and locks generative work to its
included provider and model.

## Custom API base

The default API base is `https://api.openai.com/v1`. You should
not need to change this unless you are routing through a proxy
(e.g. Cloudflare AI Gateway or a corporate egress). If you do
need a custom base:

```shell
LODGE_PROVIDER_OPENAI_API_BASE=https://your-proxy.example.com/v1
```

## Troubleshooting

**"Model not found" when the agent runs.** The model is not
enabled in Admin → Models. Click the toggle or check the model
ID matches exactly.

**401 Unauthorized on every call.** The API key is invalid or
has been rotated. Paste a new key in Admin → Providers.

**429 Too Many Requests.** You hit OpenAI's per-org rate limit.
If it persists, check
[OpenAI usage](https://platform.openai.com/usage) for a usage spike.

**"Insufficient quota" immediately.** Your OpenAI account has
no billing method or the prepaid balance is exhausted. Add a
payment method at [OpenAI billing](https://platform.openai.com/account/billing).
