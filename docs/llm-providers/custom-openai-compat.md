# Custom OpenAI-compatible provider

The "Custom OpenAI-compatible" provider lets you connect Lodge
to any endpoint that speaks the OpenAI API protocol — including
self-hosted inference servers, on-prem GPU clusters, and third-party
gateways that aren't one of the named providers.

Custom models default to the Chat Completions compatibility transport because
implementing `/v1/chat/completions` does not prove support for the Responses
API. A model registry entry may explicitly set `client_type` to `native` when
the endpoint also supports Responses WebSockets; Lodge then uses incremental
tool-round input and provider-side compaction, with setup fallback to the
compatibility transport.

Use cases:

- **vLLM** serving Llama, Mistral, or other open-weight models on
  your own hardware
- **Ollama** running models locally (macOS, Linux, Windows)
- **LM Studio** as a desktop-hosted inference backend
- **Text Generation Inference (TGI)** from Hugging Face
- **Cloudflare AI Gateway** proxying to any upstream
- Any other service that implements `/v1/chat/completions` and
  optionally `/v1/embeddings` and `/v1/models`

## Setup

1. Start your inference server and note its base URL. Examples:
   - vLLM: `http://your-gpu-host:8000/v1`
   - Ollama: `http://your-host:11434/v1`
   - LM Studio: `http://your-host:1234/v1`
   - TGI: `http://your-gpu-host:3000/v1`

2. If the server requires an API key (most self-hosted servers
   don't), note that too.

3. In Lodge, go to **Admin → Providers**, find the **Custom
   OpenAI-compatible** card, click **Edit**, and fill in:
   - **API key**: the key (or any non-empty string if the server
     doesn't validate keys — some servers require a placeholder)
   - **API base**: the full URL including the `/v1` suffix

   Or set via `.env`:

   ```shell
   LODGE_PROVIDER_CUSTOM_API_KEY=not-needed
   LODGE_PROVIDER_CUSTOM_API_BASE=http://your-gpu-host:8000/v1
   ```

   Then restart the API service.

4. Click **Test** on the Providers page to verify the endpoint is
   reachable.

5. Go to **Admin → Models** and click **Reload** to discover
   available models from the server's `/v1/models` endpoint.
   Enable the ones you want.

## Network considerations

If your inference server is on a different host or network than
the Lodge deployment:

- The Lodge `api` container makes outbound HTTP(S) calls to
  the custom base URL. Ensure the firewall allows the connection.
- For HTTPS endpoints, the server's TLS certificate must be
  trusted by the api container's root CA bundle (the default
  Python/Debian bundle). Self-signed certs will fail with
  `SSLCertVerificationError` — either add your CA to the
  container's trust store or use HTTP for private-network
  endpoints.
- If the inference server is on `localhost` (e.g. Ollama on the
  same machine), use the Docker host's IP or the special DNS
  name `host.docker.internal` — `localhost` inside the container
  refers to the container itself, not the host.

## Embedding with a custom provider

If your custom endpoint also serves an embedding model (vLLM
and TGI both support this), you can use it for both the agent
and the embedding pipeline. After Reload discovers the model,
mark it as supporting embedding in the Models admin page
(the `supports_embedding` column) and set it as the active
embedding model in **Admin → Config**.

If your server only serves chat models, use OpenAI's
`text-embedding-3-small` for embeddings and the custom provider
for the agent. Lodge can use different providers for different
pipelines.

## Security

The SSRF guard in
`backend/core/llm/providers.py`
validates custom API base URLs at configuration time:

- Must use HTTPS. The HTTPS requirement is hard-coded — there is
  no environment-variable bypass for HTTP, even on localhost.
- Must not resolve to the GCE/AWS/Azure metadata service IP
  (`169.254.169.254`).
- Must not resolve to a private, loopback, or link-local IP.

These checks prevent an operator from accidentally pointing the
LLM client at the instance metadata endpoint and leaking cloud
credentials.

## Troubleshooting

**"Connection refused" after setting the base URL.** The server
is not running or the URL is wrong. Check the port and protocol.
If the server is on the same machine, use
`http://host.docker.internal:8000/v1` instead of
`http://localhost:8000/v1`.

**Empty model catalog after Reload.** The server's `/v1/models`
endpoint returned an empty list or an unexpected format. Verify
manually: `curl http://your-host:8000/v1/models`. Some servers
(older Ollama versions) don't implement this endpoint — in that
case, add the model manually in Admin → Models → **Add custom**.

**Agent produces garbage or repeats itself.** The model may not
support the system-prompt format Lodge uses, or it may be too
small for the retrieval-augmented prompt. Try a larger model
(7B+ parameters for basic RAG; 70B+ for reliable tool use).

**"HTTPS required" error when using HTTP.** The HTTPS guard is
hard-coded — there is no env-var bypass. Front your local
OpenAI-compatible server with a reverse proxy that terminates
TLS (e.g. Caddy or `mkcert` + nginx), then point the API base at
the HTTPS URL.
