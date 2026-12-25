import { AUTH_KEY_INFO } from "./authSettingInfo";
import type { SettingInfo } from "./types";
import { defineText } from "@/lib/i18n";

const CORE_KEY_INFO: Record<string, SettingInfo> = {
  agent_model: {
    label: defineText("Agent model"),
    description: defineText(
      "LLM used for entity extraction, dedup, and the research agent. Pick from the registered models below; should support tool/function calling.",
    ),
    example: "MiniMax-M1",
  },
  openai_embedding_model: {
    label: defineText("Embedding model"),
    description: defineText(
      "Embedding model used for semantic search, entity similarity, and dedup candidate detection. Changing this means existing embeddings will mismatch new ones — only change before ingesting documents.",
    ),
    example: "text-embedding-3-small",
  },
  openai_embedding_dimensions: {
    label: defineText("Embedding dimensions"),
    description: defineText(
      "Vector size of each embedding. Must match what the embedding model produces (1536 for text-embedding-3-small, 3072 for text-embedding-3-large). Wrong value will break semantic search.",
    ),
    example: "1536",
  },
  chunk_size_tokens: {
    label: defineText("Chunk size (tokens)"),
    description: defineText(
      "Target size of each document chunk in tokens. Larger chunks preserve more context per embedding but reduce search precision. 800–1500 is typical for research documents.",
    ),
    example: "1000",
  },
  chunk_overlap_tokens: {
    label: defineText("Chunk overlap (tokens)"),
    description: defineText(
      "Tokens of overlap between adjacent chunks. Overlap prevents losing entities or context that span a chunk boundary. Usually 10–20% of chunk size.",
    ),
    example: "200",
  },
  max_tokens_per_chunk: {
    label: defineText("Max tokens per chunk"),
    description: defineText(
      "Hard ceiling on chunk size. Chunks longer than this get split. Should be safely below the embedding model's context window.",
    ),
    example: "8000",
  },
  embedding_batch_size: {
    label: defineText("Embedding batch size"),
    description: defineText(
      "How many chunks to embed in each API call. Larger batches are more efficient but cost more memory and have longer per-request latency.",
    ),
    example: "10",
  },
  auto_extract_entities: {
    label: defineText("Auto-run entity extraction"),
    description: defineText(
      "When enabled, entity extraction automatically runs after every successful document ingestion (single upload, bulk upload, or Drive sync). Disable this if you want to control extraction manually from the Pipelines view.",
    ),
    example: "true",
  },
  web_search_default_provider: {
    label: defineText("Default web-search provider"),
    description: defineText(
      "Provider used by agents and web-enrichment steps when none is selected explicitly. DDGS requires no API key; SearXNG requires the instance URL below.",
    ),
    example: "ddgs",
  },
  searxng_base_url: {
    label: defineText("SearXNG base URL"),
    description: defineText(
      "Fixed operator-managed SearXNG instance used when the SearXNG provider is selected. The instance may be internal or self-hosted and must expose its /search endpoint.",
    ),
    example: "http://searxng:8080",
  },
  exa_api_key: {
    label: defineText("Exa API key"),
    description: defineText(
      "Optional server-side API key for web-enrichment steps explicitly configured to use Exa. Stored as a secret and never saved in transform configs.",
    ),
  },
  exa_search_api_url: {
    label: defineText("Exa search API URL"),
    description: defineText(
      "Search endpoint used by managed web enrichment. Keep the default unless you are routing Exa through an approved proxy.",
    ),
    example: "https://api.exa.ai/search",
  },
  opensearch_enabled: {
    label: defineText("Enable OpenSearch"),
    description: defineText(
      "Turns on the asset catalog search index (powers cmd-K, the /search page, and admin asset pickers). When off, every search request short-circuits to an empty result and the CDC indexer is a no-op. Restart the api container after saving so every worker picks up the change.",
    ),
    example: "true",
  },
  opensearch_url: {
    label: defineText("OpenSearch URL"),
    description: defineText(
      "Base URL of the OpenSearch cluster. Use the internal docker hostname (http://opensearch:9200) for the bundled container, or your managed endpoint's URL otherwise.",
    ),
    example: "http://opensearch:9200",
  },
  opensearch_user: {
    label: defineText("OpenSearch user"),
    description: defineText(
      "Basic-auth username. Leave blank for the bundled dev container (security plugin disabled).",
    ),
    example: "admin",
  },
  opensearch_password: {
    label: defineText("OpenSearch password"),
    description: defineText(
      "Basic-auth password. Blank for the bundled dev container. Stored server-side as a secret and masked on display.",
    ),
  },
  opensearch_verify_certs: {
    label: defineText("Verify TLS certs"),
    description: defineText(
      "Whether to verify the TLS certificate of the OpenSearch endpoint. Keep on in production. Only disable for self-signed dev clusters.",
    ),
    example: "true",
  },
  // Email
  smtp_host: {
    label: defineText("SMTP host"),
    description: defineText(
      "Outbound mail server hostname. Leave blank to disable all email delivery (notification digests will queue but never send).",
    ),
    example: "smtp.gmail.com",
  },
  smtp_port: {
    label: defineText("SMTP port"),
    description: defineText(
      "Port for SMTP connection. 587 for STARTTLS, 465 for implicit TLS, 25 for plain.",
    ),
    example: "587",
  },
  smtp_user: {
    label: defineText("SMTP username"),
    description: defineText("Login for the SMTP server."),
    example: "alerts@yourdomain.com",
  },
  smtp_password: {
    label: defineText("SMTP password"),
    description: defineText(
      "Password or app-specific token. Stored as a secret.",
    ),
  },
  smtp_from: {
    label: defineText("From address"),
    description: defineText("The envelope sender shown in digest emails."),
    example: "noreply@lodge.local",
  },
  smtp_starttls: {
    label: defineText("Use STARTTLS"),
    description: defineText(
      "Upgrade the connection with STARTTLS after the initial handshake. Disable only for port 465 (implicit TLS) or local test servers.",
    ),
    example: "true",
  },
  // Object storage
  default_max_storage_gb: {
    label: defineText("Legacy aggregate storage ceiling (GiB)"),
    description: defineText(
      "Additional deployment-wide storage ceiling. Clear it to govern capacity only with resource policies; zero blocks new writes.",
    ),
  },
  object_storage_backend: {
    label: defineText("Storage backend"),
    description: defineText(
      "Where document blobs and datatable archives are stored. 'local' writes to disk inside the container; 's3' uses Amazon S3 or an S3-compatible API. Restart api + worker containers after changing.",
    ),
    example: "local",
  },
  object_storage_local_root: {
    label: defineText("Local storage path"),
    description: defineText(
      "Absolute path on the container filesystem for the local backend. Leave blank to use the default /data/objects inside the container.",
    ),
    example: "/data/objects",
  },
  object_storage_s3_bucket: {
    label: defineText("S3 bucket"),
    description: defineText("Bucket name for the S3 backend."),
    example: "my-lodge-objects",
  },
  object_storage_s3_region: {
    label: defineText("S3 region"),
    description: defineText("AWS region or equivalent for your S3 provider."),
    example: "us-east-1",
  },
  object_storage_s3_endpoint_url: {
    label: defineText("S3 endpoint URL"),
    description: defineText(
      "Custom endpoint for S3-compatible APIs (MinIO, DigitalOcean Spaces, Backblaze B2). Leave blank for AWS.",
    ),
    example: "https://nyc3.digitaloceanspaces.com",
  },
  object_storage_s3_access_key_id: {
    label: defineText("S3 access key ID"),
    description: defineText("AWS / provider access key."),
    example: "AKIAIOSFODNN7EXAMPLE",
  },
  object_storage_s3_secret_access_key: {
    label: defineText("S3 secret access key"),
    description: defineText("AWS / provider secret key. Stored as a secret."),
  },
  object_storage_encryption_key: {
    label: defineText("Encryption key"),
    description: defineText(
      'Fernet key for at-rest encryption of stored objects. Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())". Stored as a secret. Changing it makes existing encrypted blobs unreadable.',
    ),
  },
  // Snapshot backups
  backup_store: {
    label: defineText("Snapshot backup store"),
    description: defineText(
      "Where pg_dump snapshot backups are stored. Use 'local' for the container/host backup directory, 's3' for off-host S3 storage, or 'azure' to stream dumps to an Azure Blob container with the workload identity.",
    ),
    example: "local",
  },
  backup_dir: {
    label: defineText("Local snapshot path"),
    description: defineText(
      "Container filesystem path for local pg_dump snapshot backups. Ignored when Snapshot backup store is s3 or azure.",
    ),
    example: "/backups",
  },
  backup_s3_bucket: {
    label: defineText("Snapshot S3 bucket"),
    description: defineText(
      "Bucket for pg_dump snapshot backups when backup_store is s3.",
    ),
    example: "my-lodge-backups",
  },
  backup_s3_prefix: {
    label: defineText("Snapshot S3 prefix"),
    description: defineText(
      "Prefix inside the bucket for pg_dump snapshot backups.",
    ),
    example: "snapshots",
  },
  backup_s3_region: {
    label: defineText("Snapshot S3 region"),
    description: defineText(
      "AWS region or equivalent for your snapshot backup bucket.",
    ),
    example: "us-east-1",
  },
  backup_s3_endpoint_url: {
    label: defineText("Snapshot S3 endpoint URL"),
    description: defineText(
      "Custom endpoint for S3-compatible snapshot storage. Leave blank for AWS.",
    ),
    example: "https://nyc3.digitaloceanspaces.com",
  },
  backup_s3_access_key_id: {
    label: defineText("Snapshot S3 access key ID"),
    description: defineText("AWS / provider access key for snapshot backups."),
  },
  backup_s3_secret_access_key: {
    label: defineText("Snapshot S3 secret access key"),
    description: defineText(
      "AWS / provider secret key for snapshot backups. Stored as a secret.",
    ),
  },
  backup_s3_server_side_encryption: {
    label: defineText("Snapshot S3 encryption"),
    description: defineText(
      "Optional S3 ServerSideEncryption value, such as AES256 or aws:kms.",
    ),
    example: "aws:kms",
  },
  backup_s3_kms_key_id: {
    label: defineText("Snapshot S3 KMS key ID"),
    description: defineText(
      "Optional KMS key id/ARN used when Snapshot S3 encryption is aws:kms.",
    ),
  },
  backup_azure_account_url: {
    label: defineText("Snapshot Azure account URL"),
    description: defineText(
      "Blob endpoint of the storage account for pg_dump snapshot backups when backup_store is azure. Must be a bare https URL with no SAS token; the server authenticates with its managed identity.",
    ),
    example: "https://myaccount.blob.core.windows.net",
  },
  backup_azure_container: {
    label: defineText("Snapshot Azure container"),
    description: defineText(
      "Dedicated container for pg_dump snapshot backups when backup_store is azure. The identity needs Storage Blob Data Contributor on this container.",
    ),
    example: "db-backups",
  },
  pitr_drill_command: {
    label: defineText("PITR drill command"),
    description: defineText(
      "Host-safe command the Disaster recovery page may run to perform an isolated PITR restore drill. Leave blank to require operators to run the drill script manually.",
    ),
    example: "/opt/lodge/scripts/dr-pitr-drill.sh",
  },
  pitr_drill_command_timeout_seconds: {
    label: defineText("PITR drill timeout"),
    description: defineText(
      "Maximum seconds the UI-triggered PITR drill command may run before Lodge records the command as failed.",
    ),
    example: "3600",
  },
  // Observability
  otel_enabled: {
    label: defineText("Enable OpenTelemetry"),
    description: defineText(
      "Turns on distributed tracing. Requires otel_endpoint to be set. Restart the api container for change to take effect across all workers.",
    ),
    example: "false",
  },
  otel_endpoint: {
    label: defineText("OTLP endpoint"),
    description: defineText(
      "Base URL of your OTLP/HTTP collector (Jaeger, Grafana Tempo, Honeycomb, etc.). The api appends /v1/traces.",
    ),
    example: "http://otel-collector:4318",
  },
  otel_service_name: {
    label: defineText("Service name"),
    description: defineText("Resource attribute on every span."),
    example: "lodge-api",
  },
  otel_sample_ratio: {
    label: defineText("Sample ratio"),
    description: defineText(
      "Fraction of requests to sample (0.0 = none, 1.0 = all). Lower in high-traffic production deployments to cut collector cost.",
    ),
    example: "0.1",
  },
  otel_capture_sql_statement: {
    label: defineText("Capture SQL statements"),
    description: defineText(
      "Include raw SQL in db.statement span attributes. Disabled by default because query text may contain PII or secrets. Only enable for short debugging sessions.",
    ),
    example: "false",
  },
  otel_resource_attributes: {
    label: defineText("Resource attributes"),
    description: defineText(
      "Comma-separated OpenTelemetry resource tags such as deployment.environment=prod,cloud.region=us-east-2.",
    ),
    example: "deployment.environment=prod,cloud.region=us-east-2",
  },
  otel_trace_viewer_url: {
    label: defineText("Trace viewer URL"),
    description: defineText(
      "External URL to your trace UI (Jaeger, Grafana Tempo). Surfaced as a link in Admin → Observability. Must be an http(s) URL.",
    ),
    example: "https://jaeger.example.com/search",
  },
  sentry_dsn: {
    label: defineText("Sentry DSN"),
    description: defineText(
      "Sentry Data Source Name. Leave blank to disable Sentry entirely. Stored as a secret.",
    ),
    example: "https://abc123@o0.ingest.sentry.io/0",
  },
  sentry_environment: {
    label: defineText("Sentry environment"),
    description: defineText("Tag sent with every Sentry event."),
    example: "production",
  },
  sentry_traces_sample_rate: {
    label: defineText("Sentry trace sample rate"),
    description: defineText(
      "Fraction of transactions to send to Sentry for performance monitoring. 0.0 disables performance tracing.",
    ),
    example: "0.0",
  },
  // Scheduled tasks
  scheduled_tasks_enabled: {
    label: defineText("All scheduled tasks"),
    description: defineText(
      "Master kill switch. When off, no background tasks fire regardless of individual task settings. Useful during maintenance windows.",
    ),
    example: "true",
  },
  scheduled_search_index_enabled: {
    label: defineText("Search indexer"),
    description: defineText(
      "CDC pipeline that keeps the OpenSearch catalog in sync with DB changes (runs every 2 min).",
    ),
    example: "true",
  },
  scheduled_notifications_dispatch_enabled: {
    label: defineText("Notification dispatch"),
    description: defineText(
      "In-app notification delivery worker (runs every 2 min).",
    ),
    example: "true",
  },
  scheduled_email_digest_enabled: {
    label: defineText("Email digests"),
    description: defineText(
      "Outbound email digest worker (runs hourly). Requires SMTP to be configured.",
    ),
    example: "true",
  },
  scheduled_slack_dispatch_enabled: {
    label: defineText("Slack dispatch"),
    description: defineText(
      "Sends Slack notifications as direct messages from each project's Slack connection (runs every 2 min).",
    ),
    example: "true",
  },
  scheduled_webhook_dispatch_enabled: {
    label: defineText("Webhook dispatch"),
    description: defineText(
      "Outbound webhook delivery + retry worker (runs every 2 min).",
    ),
    example: "true",
  },
  scheduled_saved_search_alerts_enabled: {
    label: defineText("Saved search alerts"),
    description: defineText(
      "Evaluates alert-enabled saved searches and fires notifications on new matches (runs every 5 min).",
    ),
    example: "true",
  },
  scheduled_quality_eval_enabled: {
    label: defineText("Data quality evaluation"),
    description: defineText(
      "Runs enabled quality rules against assets (runs every 3 h).",
    ),
    example: "true",
  },
  scheduled_health_compute_enabled: {
    label: defineText("Asset health compute"),
    description: defineText(
      "Computes size, lineage counts, and lineage status per asset (runs every 6 h).",
    ),
    example: "true",
  },
  scheduled_retention_policies_enabled: {
    label: defineText("Retention policies"),
    description: defineText(
      "Archives assets older than per-kind thresholds. Off by default — enable only after reviewing your retention policy config.",
    ),
    example: "false",
  },
  scheduled_backup_enabled: {
    label: defineText("Backups"),
    description: defineText(
      "Scheduled pg_dump backups (runs daily at 04:00 UTC).",
    ),
    example: "true",
  },
  scheduled_transform_dispatch_enabled: {
    label: defineText("Transform scheduler"),
    description: defineText(
      "Runs cron-scheduled and upstream-triggered transforms (runs every 5 min).",
    ),
    example: "true",
  },
  scheduled_storage_metering_enabled: {
    label: defineText("Storage metering"),
    description: defineText(
      "Samples object storage usage for the billing/cost views (runs every 30 min).",
    ),
    example: "true",
  },
  scheduled_active_users_metering_enabled: {
    label: defineText("Active user metering"),
    description: defineText(
      "Counts active users per hour for usage reporting and billing (runs hourly).",
    ),
    example: "true",
  },
  // Auth
};

export const KEY_INFO: Record<string, SettingInfo> = {
  ...CORE_KEY_INFO,
  ...AUTH_KEY_INFO,
};
