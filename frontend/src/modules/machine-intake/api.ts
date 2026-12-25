import { apiFetch } from "@/api/client";
import { usePolledGet, type PolledFetchState } from "@/hooks/usePolledGet";
import { defineText, type LocalizedText } from "@/lib/i18n";

export const MACHINE_TELEMETRY_CONNECTOR_TYPE = "machine_telemetry";

export type IntakeHealthStatus =
  | "healthy"
  | "waiting"
  | "quiet"
  | "stalled"
  | "disconnected"
  | "failing"
  | "throttled";

export type IntakeTransport = "https_push" | "mqtt";

/** Receiving health of a machine telemetry connector's endpoint. */
export interface IntakeHealth {
  status: IntakeHealthStatus;
  detail: string;
  transport: IntakeTransport;
  token_prefix: string;
  connection_state: string;
  last_message_at: string | null;
  last_flush_at: string | null;
  last_connected_at: string | null;
  last_error: string | null;
  last_error_at: string | null;
  messages_received: number;
  messages_accepted: number;
  messages_duplicate: number;
  messages_ignored: number;
  messages_rejected: number;
  rejection_counts: Record<string, number>;
}

export interface IntakeEndpoint {
  connector_id: string;
  ingest_path: string;
  health: IntakeHealth;
  /** Whether the caller may issue the gateway token. */
  can_issue_token: boolean;
}

export interface GatewayTokenIssued {
  connector_id: string;
  token: string;
  token_prefix: string;
  ingest_path: string;
}

export interface IntakeRejectedMessage {
  received_at: string;
  topic: string;
  transport: "mqtt" | "http";
  disposition: "ignored" | "rejected";
  code: string;
}

/** What one live window read, as the pipeline run node reports it. */
export interface LiveWindowCounts {
  messages_read: number;
  rows_appended: number;
}

/** How often live health is re-read while an intake view is open. */
export const INTAKE_POLL_MS = 5000;

const BASE = "/machine-intake/connectors";

export const intakePaths = {
  endpoint: (connectorId: string) =>
    `${BASE}/${encodeURIComponent(connectorId)}/endpoint`,
  token: (connectorId: string) =>
    `${BASE}/${encodeURIComponent(connectorId)}/token`,
  rejections: (connectorId: string) =>
    `${BASE}/${encodeURIComponent(connectorId)}/rejections`,
};

export function issueGatewayToken(
  connectorId: string,
): Promise<GatewayTokenIssued> {
  return apiFetch<GatewayTokenIssued>(intakePaths.token(connectorId), {
    method: "POST",
  });
}

export type IntakeFetchState<T> = PolledFetchState<T>;

/** GET `path` (null skips), re-reading every `pollMs` so health and message
 *  ages stay live. */
export function useIntakeFetch<T>(
  path: string | null,
  pollMs: number | null = INTAKE_POLL_MS,
): IntakeFetchState<T> {
  return usePolledGet<T>(path, pollMs);
}

export function transportLabel(transport: IntakeTransport): LocalizedText {
  return transport === "mqtt"
    ? defineText("MQTT broker")
    : defineText("HTTPS push");
}

export type HealthTone = "good" | "neutral" | "warn" | "bad";

export const HEALTH_PRESENTATION: Record<
  IntakeHealthStatus,
  { label: LocalizedText; tone: HealthTone }
> = {
  healthy: { label: defineText("Receiving"), tone: "good" },
  waiting: { label: defineText("Waiting for first message"), tone: "neutral" },
  quiet: { label: defineText("Quiet"), tone: "warn" },
  stalled: { label: defineText("Worker not reporting"), tone: "bad" },
  disconnected: { label: defineText("Broker disconnected"), tone: "bad" },
  failing: { label: defineText("Failing to store"), tone: "bad" },
  throttled: { label: defineText("Throttled"), tone: "warn" },
};

/** Plain-language health detail. When storing fails or is throttled, the
 *  recorded error is shown verbatim as well. */
export const HEALTH_DETAIL: Record<IntakeHealthStatus, LocalizedText> = {
  healthy: defineText("Messages are arriving and being stored."),
  waiting: defineText("No messages received yet."),
  quiet: defineText("No message has arrived in the last 10 minutes."),
  stalled: defineText(
    "No intake worker has reported for this source recently.",
  ),
  disconnected: defineText("The broker connection is down."),
  failing: defineText("The last batch could not be stored."),
  throttled: defineText(
    "Messages are arriving faster than the project allows.",
  ),
};

const REASONS: Record<string, LocalizedText> = {
  no_matching_stream: defineText("No stream accepts this topic or event"),
  no_mapped_values: defineText("Message had none of the mapped fields"),
  group_not_allowed: defineText("Sparkplug group is not allowed"),
  missing_identity: defineText("Message did not say which record it is about"),
  missing_timestamp: defineText("Message had no timestamp"),
  invalid_timestamp: defineText("Message timestamp could not be read"),
  payload_too_large: defineText("Message was too large"),
  payload_not_json: defineText("Message was not valid JSON"),
  payload_not_object: defineText("Message was not a JSON object"),
  payload_too_deep: defineText("Message was nested too deeply"),
  unsupported_payload_encoding: defineText("Message encoding is not supported"),
  invalid_sparkplug_payload: defineText("Sparkplug payload could not be read"),
  topic_unrecognized: defineText("Topic is not one this source reads"),
  sparkplug_host_state: defineText("Sparkplug host status message"),
  message_key_conflict: defineText(
    "Same message id arrived with different content",
  ),
  payload_exceeds_retention_limit: defineText(
    "Message was too large to keep as evidence",
  ),
};

/** A known reason in plain language; an unknown code is shown verbatim. */
export function rejectionReason(code: string): LocalizedText {
  return REASONS[code] ?? code;
}

/** Reasons by count, largest first. */
export function rejectionsByCount(
  counts: Record<string, number>,
): [string, number][] {
  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

/** The full URL a gateway posts to, on whatever origin serves this app. */
export function ingestUrl(ingestPath: string): string {
  return new URL(ingestPath, window.location.origin).toString();
}

/** `live_health` / `live_window` from a pipeline run node's counts, if any. */
export function liveCountsOf(counts: unknown): {
  health: IntakeHealth | null;
  window: LiveWindowCounts | null;
} {
  const record =
    counts && typeof counts === "object"
      ? (counts as Record<string, unknown>)
      : {};
  const health = record.live_health;
  const window_ = record.live_window;
  return {
    health:
      health && typeof health === "object" && "status" in health
        ? (health as IntakeHealth)
        : null,
    window:
      window_ && typeof window_ === "object" && "rows_appended" in window_
        ? (window_ as LiveWindowCounts)
        : null,
  };
}
