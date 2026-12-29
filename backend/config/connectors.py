from typing import Literal

from pydantic import BaseModel, Field


class ConnectorSettings(BaseModel):
    # DataCite DOI minting. Disabled by default so a
    # self-hosted instance with no research-data role doesn't
    # accidentally expose a "Mint DOI" button that 500s. Operators
    # flip ``datacite_enabled`` and populate the four creds via
    # LODGE_DATACITE_* env vars after signing up at DataCite
    # Fabrica. Test-system prefix is 10.5072; production is your
    # repository's assigned prefix.
    datacite_enabled: bool = False
    datacite_api_base_url: str = "https://api.datacite.org"
    datacite_repository_id: str = ""
    datacite_password: str = ""
    datacite_prefix: str = ""
    # Landing URL template a DOI resolves to. ``{publication_id}``
    # is substituted; typically this is the public detail page for
    # the publication on your deployment's domain. DataCite
    # requires every registered DOI resolve to a live URL.
    datacite_landing_url_template: str = "http://localhost:8000/publications/{publication_id}"
    datacite_publisher_default: str = "Lodge"

    # Ingestion pipeline
    chunk_size_tokens: int = 1000
    chunk_overlap_tokens: int = 200
    max_tokens_per_chunk: int = 8000
    embedding_batch_size: int = 10
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MB
    # Large connector imports need a complete temporary source for the scanner.
    # Leave at least 1 GiB of the 8 GiB consumption-worker disk for other work.
    connector_staging_limit_bytes: int = 7 * 1024**3

    # Chunked uploads. A single-request upload can never exceed the
    # reverse proxy's ``client_max_body_size`` (50 MB in the bundled
    # nginx config) and is held whole in API memory while it is read, so
    # anything larger arrives as a sequence of chunks that are staged in
    # object storage and concatenated server-side on completion.
    #
    # ``upload_chunk_bytes`` is the server-chosen part size. It must stay
    # comfortably under the proxy body limit -- each chunk is one
    # ordinary request -- and larger parts mean fewer round trips but a
    # coarser resume point after a dropped connection.
    upload_chunk_bytes: int = Field(default=8 * 1024 * 1024, ge=1, le=8 * 1024 * 1024)
    # Absolute ceiling for a chunked upload. Completion streams the
    # staged parts into one object a chunk at a time, so API memory does
    # not scale with the file. Application encryption also streams through
    # a bounded pipe directly to Blob storage. Completion does not require
    # local scratch space for the complete file.
    max_chunked_upload_bytes: int = (
        50_000_000_000  # 50 GB; scanner admission may impose a lower bound.
    )
    # How long an unfinished upload session keeps its staged parts before
    # the retention sweep reclaims them. Long enough to survive a laptop
    # closing mid-upload, short enough that abandoned staging does not
    # accumulate.
    upload_session_ttl_hours: int = 24

    # Entity-extraction throughput. These drive the foundry-style batch
    # orchestrator (run extraction over a whole corpus) and the per-document
    # extractor's re-chunk window. Each batch snapshots these at create time so
    # a later settings change never rewrites an in-flight batch's plan.
    #
    # ``extraction_chunk_size_tokens`` is the structural re-chunk window the
    # single-pass extractor reads per LLM call: bigger windows mean fewer LLM
    # round-trips per document (the cross-chunk roster still carries coreference
    # across windows, so no entities are dropped at the boundary).
    extraction_chunk_size_tokens: int = 6000
    # Default worker-pool width for a batch (documents processed concurrently).
    extraction_default_concurrency: int = 4
    # Consecutive rate-limit (HTTP 429) hits that trip the batch circuit
    # breaker: the runner pauses the batch instead of hammering a throttled
    # provider. 0 disables the breaker.
    extraction_rate_limit_stop: int = 12

    # Idle-session timeout in minutes (in addition to the JWT exp).
    # 0 = disabled. When set, every authenticated request stamps the
    # token's ``last_activity`` in Redis; if the elapsed gap exceeds
    # this many minutes the token is rejected even though the JWT exp
    # hasn't passed. Tradeoff: one Redis touch per authenticated
    # request, against the SOC2/HIPAA inactivity-timeout requirement.
    auth_idle_timeout_minutes: int = 0

    # Active agent model. Credentials resolve through the selected model's
    # provider settings below.
    agent_model: str = ""

    # Ceiling on a single agent turn's output, tool-call arguments included.
    # This has to clear the largest payload the agent legitimately writes,
    # which is a source file. At the old 4096 a well-formatted React component
    # did not fit, so the model minified its own code to make writes land.
    # Lower it only for a model whose provider caps output below this.
    agent_max_output_tokens: int = 32_000

    # Per-provider LLM credentials. Each provider's models are only
    # "available" in dropdowns when its api_key is set.
    provider_openai_api_key: str = ""
    provider_openai_api_base: str = "https://api.openai.com/v1"
    provider_anthropic_api_key: str = ""
    provider_anthropic_api_base: str = "https://api.anthropic.com/v1"
    provider_google_ai_studio_api_key: str = ""
    provider_google_ai_studio_api_base: str = (
        "https://generativelanguage.googleapis.com/v1beta/openai"
    )
    provider_xai_api_key: str = ""
    provider_xai_api_base: str = "https://api.x.ai/v1"
    provider_mistral_api_key: str = ""
    provider_mistral_api_base: str = "https://api.mistral.ai/v1"
    provider_deepseek_api_key: str = ""
    provider_deepseek_api_base: str = "https://api.deepseek.com/v1"
    provider_minimax_api_key: str = ""
    provider_minimax_api_base: str = "https://api.minimaxi.chat/v1"
    provider_openrouter_api_key: str = ""
    provider_openrouter_api_base: str = "https://openrouter.ai/api/v1"
    provider_azure_openai_api_key: str = ""
    provider_azure_openai_api_base: str = ""
    provider_custom_api_key: str = ""
    provider_custom_api_base: str = ""

    # Managed transform providers. API keys stay in server settings,
    # not in per-transform operation_config blobs.
    web_search_default_provider: Literal["ddgs", "searxng"] = "ddgs"
    searxng_base_url: str = ""
    exa_api_key: str = ""
    exa_search_api_url: str = "https://api.exa.ai/search"

    # Managed geocoding. Production uses Azure Maps with Microsoft Entra
    # authentication; self-hosted installs can retain the explicitly selected
    # Nominatim provider. The Azure Maps client ID is the Maps account unique
    # ID (not an application secret).
    geocode_default_provider: Literal["azure_maps", "nominatim"] = "nominatim"
    azure_maps_client_id: str = ""
    azure_maps_api_version: str = "2025-01-01"
    geocode_cache_success_ttl_days: int = 365
    geocode_cache_not_found_ttl_days: int = 30

    # Auto-run entity extraction after successful document ingestion
    auto_extract_entities: bool = True

    # Public base URL used to construct connector OAuth callback URLs.
    # Set this when provider consoles require stable HTTPS callbacks and
    # the app is behind a reverse proxy. Falls back to frontend_url.
    connector_oauth_base_url: str = ""

    # Google Drive and Gmail connector OAuth credentials.
    google_drive_client_id: str = ""
    google_drive_client_secret: str = ""

    # OneDrive / Microsoft Graph connector.
    # Register an app at https://entra.microsoft.com -> App registrations.
    # Redirect URI: https://<your-domain>/api/connectors/oauth/onedrive/callback
    # Required API permissions (delegated): offline_access, Files.Read, User.Read
    # `microsoft_tenant_id` defaults to "common" which accepts both personal
    # and work/school accounts; single-tenant orgs should set their tenant GUID.
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    microsoft_tenant_id: str = "common"

    # Notion connector OAuth.
    # Redirect URI: https://<your-domain>/api/connectors/oauth/notion/callback
    airtable_client_id: str = ""
    airtable_client_secret: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    github_app_slug: str = ""

    quickbooks_client_id: str = ""
    quickbooks_client_secret: str = ""

    # HubSpot and Salesloft connector OAuth.
    # Redirect URI: https://<your-domain>/api/connectors/oauth/<hubspot|salesloft>/callback
    hubspot_client_id: str = ""
    hubspot_client_secret: str = ""
    salesloft_client_id: str = ""
    salesloft_client_secret: str = ""

    # Slack, Asana, Jira (Atlassian) and Dropbox Sign connector OAuth. Each
    # also accepts a pasted key when its sign-in is not set up.
    # Redirect URI: https://<your-domain>/api/connectors/oauth/<type>/callback
    slack_client_id: str = ""
    slack_client_secret: str = ""
    slack_signing_secret: str = ""
    asana_client_id: str = ""
    asana_client_secret: str = ""
    jira_client_id: str = ""
    jira_client_secret: str = ""
    dropbox_sign_client_id: str = ""
    dropbox_sign_client_secret: str = ""

    # DocuSign eSignature connector OAuth (Authorization Code Grant).
    # ``account-d.docusign.com`` for developer accounts, ``account.docusign.com``
    # for live accounts after DocuSign's go-live review.
    docusign_client_id: str = ""
    docusign_client_secret: str = ""
    docusign_oauth_host: Literal["account.docusign.com", "account-d.docusign.com"] = (
        "account.docusign.com"
    )

    notion_client_id: str = ""
    notion_client_secret: str = ""

    # Connector stream state checkpointing — how many records an
    # internal-state stream (Postgres tables, API sources) processes
    # before persisting its cursor to `connector_stream_states`.
    # Lower = safer (a worker crash re-fetches fewer records) but
    # more write IOPS. Defaults tuned for DB streams; file sources
    # (Drive, OneDrive) don't use this since they dedup via the
    # Documents table instead.
    connector_stream_checkpoint_every: int = 100

    # Process-wide budget for the upsert key-index cache, in cached key rows.
    # The default suits API processes; batch-worker deployments raise it via
    # LODGE_UPSERT_KEY_CACHE_MAX_ROWS sized to worker memory divided by
    # worker processes at ~200 bytes per row. A budget smaller than the
    # combined key count of concurrently syncing tables causes eviction
    # churn that degrades every upsert back to per-commit blob re-reads.
    upsert_key_cache_max_rows: int = 1_500_000

    # Live table append batching. Table-producing streams buffer rows and
    # commit bounded append batches instead of letting a long-running stream
    # grow one huge in-memory frame or one tiny file per event. The buffer
    # flushes as soon as any threshold is reached.
    live_table_append_flush_rows: int = 5_000
    live_table_append_flush_bytes: int = 64 * 1024 * 1024
    live_table_append_flush_seconds: float = 30.0

    # Postgres read-only connector — statement timeout in seconds
    # for SELECT queries against the operator's source database.
    # Defense in depth against slow or runaway queries; the operator
    # should also set a statement_timeout on the database role as a
    # second layer of protection.
    connector_postgres_statement_timeout_seconds: int = 30

    # Machine telemetry intake. A source may ask the intake worker to connect out
    # to its plant broker, so broker hosts are held to the same public-address
    # rule as other server-side fetches. A broker on a private network (a plant
    # LAN, a VPN peer) is reachable only when the operator lists its exact
    # hostname or IP here; tenants cannot widen this list.
    machine_intake_private_broker_hosts: str = ""
    # Longest a batch waits for more messages, and the most it holds, before the
    # worker retains and interprets it. Larger batches mean fewer table commits.
    machine_intake_flush_seconds: float = 2.0
    machine_intake_flush_messages: int = 500
    # Ceilings applied to every source, over HTTP and MQTT alike. A batch that would
    # exceed either is refused whole (HTTP 429; MQTT is left unacknowledged and retried
    # after a pause). Tenants cannot raise them.
    machine_intake_messages_per_minute: int = 60_000
    machine_intake_daily_bytes: int = 5 * 1024 * 1024 * 1024
    # Prometheus port for the intake worker, scraped as job lodge-machine-intake.
    machine_intake_metrics_port: int = 9195

    # CORS. cors_origins[0] is the dev fallback for post-OAuth redirects
    # when frontend_url is unset; keep the canonical Vite dev URL first.
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]
    frontend_url: str = ""  # Post-login redirect; falls back to cors_origins[0]
    # Optional server-to-server origin for WOPI callbacks. In host-native
    # local dev, Collabora runs in Docker and cannot call the browser-facing
    # 127.0.0.1 frontend URL, so the edit session can point WOPISrc at
    # host.docker.internal while keeping cool_url/PostMessageOrigin on
    # frontend_url.
    wopi_callback_origin: str = ""
    # Optional browser-facing Collabora origin. Production normally serves
    # Collabora from the same public origin under /collabora via nginx. In
    # host-native Vite dev, the Vite HTTP proxy can choke on Collabora's
    # cool.html response, so local stacks point the iframe directly at the
    # sidecar on 127.0.0.1:9980 while WOPI callbacks still use
    # wopi_callback_origin.
    collabora_public_origin: str = ""
