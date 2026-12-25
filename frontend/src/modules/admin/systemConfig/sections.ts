import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export const MODEL_DROPDOWN_KEYS = new Set([
  "agent_model",
  "openai_embedding_model",
]);

export const SECTIONS: {
  title: LocalizedText;
  description: LocalizedText;
  keys: string[];
}[] = [
  {
    title: defineText("Active models"),
    description: defineText(
      "The LLM and embedding model the agent, extractor, and search path use. Pick from models registered in the Models view.",
    ),
    keys: [
      "agent_model",
      "openai_embedding_model",
      "openai_embedding_dimensions",
    ],
  },
  {
    title: defineText("Ingestion"),
    description: defineText(
      "How documents are chunked, embedded, and processed. Defaults work well for most research corpora.",
    ),
    keys: [
      "chunk_size_tokens",
      "chunk_overlap_tokens",
      "max_tokens_per_chunk",
      "embedding_batch_size",
      "auto_extract_entities",
    ],
  },
  {
    title: defineText("Managed transforms"),
    description: defineText(
      "Web discovery uses DDGS by default with no key. Configure SearXNG for a self-hosted alternative or Exa for existing paid enrichment workflows. Changes apply to the current API worker immediately and to background workers on their next settings refresh.",
    ),
    keys: [
      "web_search_default_provider",
      "searxng_base_url",
      "exa_api_key",
      "exa_search_api_url",
    ],
  },
  {
    title: defineText("Search"),
    description: defineText(
      "OpenSearch cluster used for the asset catalog index. After saving, restart the api container so all workers pick up the change, then trigger a reindex from Admin → Search.",
    ),
    keys: [
      "opensearch_enabled",
      "opensearch_url",
      "opensearch_user",
      "opensearch_password",
      "opensearch_verify_certs",
    ],
  },
  {
    title: defineText("Email"),
    description: defineText(
      "SMTP server used for notification digests and alert emails. Leave smtp_host blank to disable outbound email entirely.",
    ),
    keys: [
      "smtp_host",
      "smtp_port",
      "smtp_user",
      "smtp_password",
      "smtp_from",
      "smtp_starttls",
    ],
  },
  {
    title: defineText("Object Storage"),
    description: defineText(
      "Where document blobs and datatable archives are stored. Restart api + worker after changing the backend or S3 credentials.",
    ),
    keys: [
      "default_max_storage_gb",
      "object_storage_backend",
      "object_storage_local_root",
      "object_storage_s3_bucket",
      "object_storage_s3_region",
      "object_storage_s3_endpoint_url",
      "object_storage_s3_access_key_id",
      "object_storage_s3_secret_access_key",
      "object_storage_encryption_key",
    ],
  },
  {
    title: defineText("Snapshot Backups"),
    description: defineText(
      "Where pg_dump snapshot backups are stored. This is separate from WAL-G/PITR, which is configured on the Disaster recovery page.",
    ),
    keys: [
      "backup_store",
      "backup_dir",
      "backup_s3_bucket",
      "backup_s3_prefix",
      "backup_s3_region",
      "backup_s3_endpoint_url",
      "backup_s3_access_key_id",
      "backup_s3_secret_access_key",
      "backup_s3_server_side_encryption",
      "backup_s3_kms_key_id",
      "backup_azure_account_url",
      "backup_azure_container",
      "pitr_drill_command",
      "pitr_drill_command_timeout_seconds",
    ],
  },
  {
    title: defineText("Observability"),
    description: defineText(
      "OpenTelemetry distributed tracing and Sentry error monitoring.",
    ),
    keys: [
      "otel_enabled",
      "otel_endpoint",
      "otel_service_name",
      "otel_sample_ratio",
      "otel_capture_sql_statement",
      "otel_resource_attributes",
      "otel_trace_viewer_url",
      "sentry_dsn",
      "sentry_environment",
      "sentry_traces_sample_rate",
    ],
  },
  {
    title: defineText("Scheduled Tasks"),
    description: defineText(
      "Enable or disable background workers. The master switch (All scheduled tasks) overrides every individual toggle. Cron expressions are env-only.",
    ),
    keys: [
      "scheduled_tasks_enabled",
      "scheduled_search_index_enabled",
      "scheduled_notifications_dispatch_enabled",
      "scheduled_email_digest_enabled",
      "scheduled_slack_dispatch_enabled",
      "scheduled_webhook_dispatch_enabled",
      "scheduled_saved_search_alerts_enabled",
      "scheduled_quality_eval_enabled",
      "scheduled_health_compute_enabled",
      "scheduled_retention_policies_enabled",
      "scheduled_backup_enabled",
      "scheduled_transform_dispatch_enabled",
      "scheduled_storage_metering_enabled",
      "scheduled_active_users_metering_enabled",
    ],
  },
  {
    title: defineText("Auth"),
    description: defineText(
      "Runtime-editable authentication settings. Authentication has a dedicated operator page for the same controls.",
    ),
    keys: [
      "oidc_enabled",
      "oidc_provider_url",
      "oidc_client_id",
      "oidc_client_secret",
      "oidc_redirect_uri",
      "oidc_scopes",
      "oidc_auto_create_users",
      "oidc_require_invitation",
      "oidc_require_mfa",
      "oidc_required_amr_values",
      "oidc_allowed_email_domains",
      "oidc_allowed_google_hd",
      "oidc_allowed_groups",
      "oidc_admin_groups",
      "oidc_groups_claim",
      "auth_idle_timeout_minutes",
      "scim_auth_token",
      "saml_enabled",
      "saml_sp_entity_id",
      "saml_sp_base_url",
      "saml_idp_entity_id",
      "saml_idp_sso_url",
      "saml_idp_certificate",
      "saml_sp_certificate",
      "saml_sp_private_key",
      "saml_auto_create_users",
      "saml_allowed_email_domains",
      "saml_attr_email",
      "saml_attr_display_name",
    ],
  },
];
