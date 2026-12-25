import { apiFetch } from "@/api/client";

export interface FirecrawlIntegrationStatus {
  local_base_url: string;
  local_status: "running" | "unreachable";
  local_message: string | null;
  cloud_base_url: string;
  cloud_credentials_mode: "pipeline_node";
  cloud_message: string;
}

export async function getFirecrawlIntegrationStatus(
  signal?: AbortSignal,
): Promise<FirecrawlIntegrationStatus> {
  return apiFetch<FirecrawlIntegrationStatus>("/firecrawl-config", { signal });
}

// ---------------------------------------------------------------------------
// Email delivery (Resend)
// ---------------------------------------------------------------------------

/** Tenant-secret store keys that hold the tenant's Resend integration
 *  config. The API key is a credential; the sender identity (from
 *  address + optional reply-to) is not, but it lives in the same store so
 *  all email delivery config is set in one place. Mirrors the backend
 *  constants in ``backend/modules/communications/email_sender.py``. */
export const RESEND_API_KEY_SECRET = "resend.api_key";
export const RESEND_FROM_ADDRESS_SECRET = "resend.from_address";
export const RESEND_REPLY_TO_SECRET = "resend.reply_to";

/** Tenant-secret store keys for the SMTP provider (e.g. a Gmail App
 *  Password). Mirrors the backend constants in
 *  ``backend/modules/communications/smtp_sender.py``. Only username +
 *  password are required; host/port/from_address have Gmail defaults. */
export const SMTP_USERNAME_SECRET = "smtp.username";
export const SMTP_PASSWORD_SECRET = "smtp.password";
export const SMTP_HOST_SECRET = "smtp.host";
export const SMTP_PORT_SECRET = "smtp.port";
export const SMTP_FROM_ADDRESS_SECRET = "smtp.from_address";

export interface AdminTenant {
  id: string;
  name: string;
}

/** Metadata projection of a tenant secret (no plaintext/ciphertext). Matches
 *  the ``GET /admin/tenants/{id}/secrets`` response. */
interface TenantSecretRow {
  id: string;
  key: string;
  last_rotated_at: string;
}

/** Derived, display-ready status of a tenant's Resend integration. The
 *  secrets store never returns stored values, so we surface presence +
 *  last-rotated only. */
export interface EmailDeliveryConfig {
  apiKeyConfigured: boolean;
  apiKeyLastRotated: string | null;
  fromAddressConfigured: boolean;
  fromAddressLastRotated: string | null;
  replyToConfigured: boolean;
  replyToLastRotated: string | null;
  smtp: SmtpDeliveryConfig;
}

/** Derived status of a tenant's SMTP integration, from the same
 *  secrets-list response. Values are never returned by the store. */
export interface SmtpDeliveryConfig {
  usernameConfigured: boolean;
  usernameLastRotated: string | null;
  passwordConfigured: boolean;
  passwordLastRotated: string | null;
  hostLastRotated: string | null;
  portLastRotated: string | null;
  fromAddressLastRotated: string | null;
}

export async function listAdminTenants(
  signal?: AbortSignal,
): Promise<AdminTenant[]> {
  return apiFetch<AdminTenant[]>("/admin/tenants", { signal });
}

/** Derive display-ready email delivery status from the secret-metadata rows.
 *  Shared by the system-admin (tenant-by-id) and tenant self-service paths so
 *  both surfaces read identically. */
function deriveEmailDeliveryConfig(
  rows: TenantSecretRow[],
): EmailDeliveryConfig {
  const find = (key: string): TenantSecretRow | null =>
    rows.find((row) => row.key === key) ?? null;
  const apiKey = find(RESEND_API_KEY_SECRET);
  const fromAddress = find(RESEND_FROM_ADDRESS_SECRET);
  const replyTo = find(RESEND_REPLY_TO_SECRET);
  const smtpUsername = find(SMTP_USERNAME_SECRET);
  const smtpPassword = find(SMTP_PASSWORD_SECRET);
  const smtpHost = find(SMTP_HOST_SECRET);
  const smtpPort = find(SMTP_PORT_SECRET);
  const smtpFrom = find(SMTP_FROM_ADDRESS_SECRET);
  return {
    apiKeyConfigured: apiKey !== null,
    apiKeyLastRotated: apiKey?.last_rotated_at ?? null,
    fromAddressConfigured: fromAddress !== null,
    fromAddressLastRotated: fromAddress?.last_rotated_at ?? null,
    replyToConfigured: replyTo !== null,
    replyToLastRotated: replyTo?.last_rotated_at ?? null,
    smtp: {
      usernameConfigured: smtpUsername !== null,
      usernameLastRotated: smtpUsername?.last_rotated_at ?? null,
      passwordConfigured: smtpPassword !== null,
      passwordLastRotated: smtpPassword?.last_rotated_at ?? null,
      hostLastRotated: smtpHost?.last_rotated_at ?? null,
      portLastRotated: smtpPort?.last_rotated_at ?? null,
      fromAddressLastRotated: smtpFrom?.last_rotated_at ?? null,
    },
  };
}

export async function getEmailDeliveryConfig(
  tenantId: string,
  signal?: AbortSignal,
): Promise<EmailDeliveryConfig> {
  const rows = await apiFetch<TenantSecretRow[]>(
    `/admin/tenants/${encodeURIComponent(tenantId)}/secrets`,
    { signal },
  );
  return deriveEmailDeliveryConfig(rows);
}

// ---------------------------------------------------------------------------
// Tenant self-service (a tenant admin configuring their OWN tenant). No tenant
// id in the path — the backend resolves it from the request's tenant context,
// so a tenant admin can never address another tenant. Only email-delivery keys
// are writable here.
// ---------------------------------------------------------------------------

export async function getMyEmailDeliveryConfig(
  signal?: AbortSignal,
): Promise<EmailDeliveryConfig> {
  const rows = await apiFetch<TenantSecretRow[]>("/admin/email-delivery", {
    signal,
  });
  return deriveEmailDeliveryConfig(rows);
}

export async function setMyEmailSecret(
  key: string,
  value: string,
): Promise<void> {
  await apiFetch(`/admin/email-delivery/secrets/${encodeURIComponent(key)}`, {
    method: "PUT",
    body: JSON.stringify({ value }),
  });
}

export async function clearMyEmailSecret(key: string): Promise<void> {
  await apiFetch(`/admin/email-delivery/secrets/${encodeURIComponent(key)}`, {
    method: "DELETE",
  });
}

/** Set or rotate a tenant secret (write-only). PUT
 *  ``/admin/tenants/{id}/secrets/{key}`` — the plaintext is never echoed
 *  back, even on create. System-admin gated at the backend. */
export async function setTenantSecret(
  tenantId: string,
  key: string,
  value: string,
): Promise<void> {
  await apiFetch(
    `/admin/tenants/${encodeURIComponent(tenantId)}/secrets/${encodeURIComponent(key)}`,
    { method: "PUT", body: JSON.stringify({ value }) },
  );
}

/** Remove a tenant secret. Idempotent (backend returns 204 either way). */
export async function clearTenantSecret(
  tenantId: string,
  key: string,
): Promise<void> {
  await apiFetch(
    `/admin/tenants/${encodeURIComponent(tenantId)}/secrets/${encodeURIComponent(key)}`,
    { method: "DELETE" },
  );
}

/** Result of a successful test send. ``provider_message_id`` is the
 *  Resend message id (may be null if the provider omitted it). No secret
 *  is ever part of this payload. */
export interface TestEmailResult {
  delivered: boolean;
  provider_message_id: string | null;
}

/** Send a real test email through the tenant's Resend config to verify
 *  delivery. POST ``/admin/tenants/{id}/email/test-send`` — system-admin
 *  gated. The backend resolves the sender identity from the tenant
 *  secrets store; the caller only supplies the recipient. A configuration
 *  or provider failure surfaces as a 4xx whose ``detail`` (carried on the
 *  thrown ``ApiRequestError.message``) explains exactly what went wrong. */
export async function sendTestEmail(
  tenantId: string,
  to: string,
  provider: "resend" | "smtp" = "resend",
): Promise<TestEmailResult> {
  return apiFetch<TestEmailResult>(
    `/admin/tenants/${encodeURIComponent(tenantId)}/email/test-send`,
    { method: "POST", body: JSON.stringify({ to, provider }) },
  );
}

/** Tenant self-service test send (caller's own tenant). */
export async function sendMyTestEmail(
  to: string,
  provider: "resend" | "smtp" = "resend",
): Promise<TestEmailResult> {
  return apiFetch<TestEmailResult>("/admin/email-delivery/test-send", {
    method: "POST",
    body: JSON.stringify({ to, provider }),
  });
}

// ---------------------------------------------------------------------------
// Per-user sender identity (from + reply-to). Any authenticated user manages
// their own; outreach they approve is delivered from this identity, layered
// over the tenant default. Neither field is a secret.
// ---------------------------------------------------------------------------

export interface EmailIdentity {
  from_address: string | null;
  reply_to: string | null;
}

export async function getMyEmailIdentity(
  signal?: AbortSignal,
): Promise<EmailIdentity> {
  return apiFetch<EmailIdentity>("/users/me/email-identity", { signal });
}

/** Replace the caller's sender identity. A blank field clears that part
 *  (replace-not-merge — send the full state on every write). */
export async function setMyEmailIdentity(
  identity: EmailIdentity,
): Promise<EmailIdentity> {
  return apiFetch<EmailIdentity>("/users/me/email-identity", {
    method: "PUT",
    body: JSON.stringify(identity),
  });
}

export async function clearMyEmailIdentity(): Promise<EmailIdentity> {
  return apiFetch<EmailIdentity>("/users/me/email-identity", {
    method: "DELETE",
  });
}

// ---------------------------------------------------------------------------
// Personal email provider. The Resend key is write-only and scoped to the
// authenticated user; responses expose presence and rotation time only.
// Gmail sends through one of the user's own Gmail connector logins.
// ---------------------------------------------------------------------------

export type PersonalEmailProvider = "resend" | "gmail";

export interface PersonalEmailSettings {
  provider: PersonalEmailProvider | null;
  from_address: string | null;
  reply_to: string | null;
  /** The mailbox Google reported for the chosen Gmail login. */
  gmail_address: string | null;
  gmail_account_id: string | null;
  resend_api_key_configured: boolean;
  resend_api_key_updated_at: string | null;
  ready: boolean;
}

export interface PersonalEmailSettingsUpdate {
  provider: PersonalEmailProvider | null;
  from_address: string | null;
  reply_to: string | null;
  gmail_account_id: string | null;
}

/** One of the caller's own Gmail connector logins. */
export interface PersonalGmailLogin {
  id: string;
  display_name: string;
  status: string;
  can_send: boolean;
  /** A project whose Connections page opens this login, if any. */
  project_id: string | null;
  created_at: string;
}

export async function listMyGmailLogins(
  signal?: AbortSignal,
): Promise<PersonalGmailLogin[]> {
  const body = await apiFetch<{ logins: PersonalGmailLogin[] }>(
    "/users/me/email-sender/gmail-logins",
    { signal },
  );
  return body.logins;
}

export async function getMyEmailSender(
  signal?: AbortSignal,
): Promise<PersonalEmailSettings> {
  return apiFetch<PersonalEmailSettings>("/users/me/email-sender", { signal });
}

export async function updateMyEmailSender(
  settings: PersonalEmailSettingsUpdate,
): Promise<PersonalEmailSettings> {
  return apiFetch<PersonalEmailSettings>("/users/me/email-sender", {
    method: "PUT",
    body: JSON.stringify(settings),
  });
}

export async function setMyEmailSenderSecret(
  key: "resend.api_key",
  value: string,
): Promise<PersonalEmailSettings> {
  return apiFetch<PersonalEmailSettings>(
    `/users/me/email-sender/secrets/${encodeURIComponent(key)}`,
    { method: "PUT", body: JSON.stringify({ value }) },
  );
}

export async function clearMyEmailSenderSecret(
  key: "resend.api_key",
): Promise<PersonalEmailSettings> {
  return apiFetch<PersonalEmailSettings>(
    `/users/me/email-sender/secrets/${encodeURIComponent(key)}`,
    { method: "DELETE" },
  );
}

export async function testMyEmailSender(
  to: string,
): Promise<TestEmailResult & { provider: string }> {
  return apiFetch<TestEmailResult & { provider: string }>(
    "/users/me/email-sender/test-send",
    { method: "POST", body: JSON.stringify({ to }) },
  );
}

export async function clearMyEmailSender(): Promise<PersonalEmailSettings> {
  return apiFetch<PersonalEmailSettings>("/users/me/email-sender", {
    method: "DELETE",
  });
}
