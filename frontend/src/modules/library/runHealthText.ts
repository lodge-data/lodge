import {
  IconFileSearch,
  IconPlugConnected,
  IconRoute,
  IconTableExport,
  IconTopologyStar3,
  IconUsersGroup,
  type TablerIcon,
} from "@tabler/icons-react";
import type { PillTone } from "@/components/ui/pill-tones";
import type { AttentionItem, Translate } from "./runAttention";

/** What kind of work a failing source is, in the words the app uses for it. */
export function kindLabel(kind: string, i18nT: Translate): string {
  switch (kind) {
    case "connection":
    case "sync":
      return i18nT("Connection");
    case "pipeline":
    case "legacy_pipeline":
      return i18nT("Pipeline");
    case "mapping":
      return i18nT("Mapping");
    case "extraction":
      return i18nT("Pull from files");
    case "resolution":
      return i18nT("Duplicates");
    case "projection":
      return i18nT("Data Map processing");
    default:
      return kind.replaceAll("_", " ");
  }
}

const KIND_ICONS: Record<string, TablerIcon> = {
  connection: IconPlugConnected,
  sync: IconPlugConnected,
  pipeline: IconRoute,
  legacy_pipeline: IconRoute,
  mapping: IconTableExport,
  extraction: IconFileSearch,
  resolution: IconUsersGroup,
  projection: IconTopologyStar3,
};

export function kindIcon(kind: string): TablerIcon {
  return KIND_ICONS[kind] ?? IconRoute;
}

const DANGER = new Set(["failed", "error", "blocked", "timed_out"]);
const WARN = new Set([
  "disconnected",
  "paused",
  "partial",
  "partially_completed",
  "needs_reconnect",
]);
const RUNNING = new Set([
  "running",
  "queued",
  "pending",
  "in_progress",
  "starting",
  "retrying",
]);
const GOOD = new Set(["complete", "completed", "succeeded", "success"]);

/** The pill colour for a run or source status. */
export function statusTone(status: string | null): PillTone {
  if (!status) return "neutral";
  if (DANGER.has(status)) return "danger";
  if (WARN.has(status)) return "warn";
  if (RUNNING.has(status)) return "accent";
  if (GOOD.has(status)) return "good";
  return "neutral";
}

/** A run or source status as a short label. */
export function statusLabel(status: string | null, i18nT: Translate): string {
  switch (status) {
    case null:
      return i18nT("Never run");
    case "failed":
      return i18nT("Failed");
    case "error":
      return i18nT("Error");
    case "blocked":
      return i18nT("Blocked");
    case "timed_out":
      return i18nT("Timed out");
    case "disconnected":
      return i18nT("Disconnected");
    case "paused":
      return i18nT("Paused");
    case "running":
    case "in_progress":
    case "starting":
      return i18nT("Running");
    case "queued":
    case "pending":
      return i18nT("Queued");
    case "retrying":
      return i18nT("Retrying");
    case "complete":
    case "completed":
    case "succeeded":
    case "success":
      return i18nT("Complete");
    case "cancelled":
      return i18nT("Cancelled");
    case "skipped":
      return i18nT("Skipped");
    case "active":
      return i18nT("Active");
    default:
      return status.replaceAll("_", " ");
  }
}

/** The pill for one failing source. */
export function attentionStatus(
  item: AttentionItem,
  i18nT: Translate,
): { label: string; tone: PillTone } {
  if (item.finished_with_failures)
    return { label: i18nT("Finished with failures"), tone: "warn" };
  if (item.needs_reconnect)
    return { label: i18nT("Needs reconnect"), tone: "danger" };
  return {
    label: statusLabel(item.status, i18nT),
    tone: statusTone(item.status),
  };
}

function errorKindText(kind: string, i18nT: Translate): string | null {
  switch (kind) {
    case "auth_revoked":
      return i18nT(
        "Sign-in expired or was revoked. Reconnect to resume syncs.",
      );
    case "permission_drift":
      return i18nT(
        "The source stopped letting Lodge read something this connection is set to read.",
      );
    case "credentials_corrupted":
      return i18nT(
        "The saved sign-in can't be read. Reconnect to resume syncs.",
      );
    case "folder_not_found":
      return i18nT(
        "Something this connection reads was moved, deleted, or is no longer shared.",
      );
    case "schema_mismatch":
      return i18nT("The source answered in a way Lodge did not expect.");
    case "config_invalid":
      return i18nT("The connection settings are incomplete or invalid.");
    case "rate_limited":
      return i18nT("The source is limiting how often Lodge can read it.");
    case "upstream_5xx":
      return i18nT("The source service had an error.");
    case "network":
      return i18nT("Lodge couldn't reach the source.");
    case "resource_exhausted":
      return i18nT("The run ran out of memory or time.");
    case "runtime_environment":
      return i18nT("The run hit a problem inside Lodge.");
    case "not_implemented":
      return i18nT("This source doesn't support that yet.");
    default:
      return null;
  }
}

function genericReason(item: AttentionItem, i18nT: Translate): string {
  if (item.status === "blocked")
    return i18nT("The last run was blocked before it finished.");
  if (item.kind === "connection" || item.kind === "sync")
    return i18nT("The last sync failed.");
  return i18nT("The last run failed.");
}

/**
 * One plain line saying why a source needs attention. The server words each
 * stored error for the person who has to act (what happened, what to do), so
 * its reason comes first. A line for the error kind or the status covers an
 * entry with no stored error.
 */
export function attentionHeadline(
  item: AttentionItem,
  i18nT: Translate,
): string {
  if (item.kind === "connection" && item.status === "disconnected")
    return i18nT("Disconnected. Reconnect to resume syncs.");
  const reason = item.reason?.trim();
  if (reason) return reason;
  const fromKind = item.error_kind
    ? errorKindText(item.error_kind, i18nT)
    : null;
  if (fromKind) return fromKind;
  if (item.needs_reconnect)
    return i18nT("Sign-in expired or was revoked. Reconnect to resume syncs.");
  if (item.failed_items > 0)
    return i18nT(
      "{count, plural, one {# item failed} other {# items failed}}",
      { count: item.failed_items },
    );
  return genericReason(item, i18nT);
}

/** Failures that read the same, shown as one row with a count. */
export interface AttentionGroup {
  key: string;
  kind: string;
  headline: string;
  items: AttentionItem[];
}

/**
 * Group failures of the same kind that show the same status and headline.
 * Groups keep the order of their newest member, and members stay newest
 * first.
 */
export function groupAttention(
  items: AttentionItem[],
  i18nT: Translate,
): AttentionGroup[] {
  const groups = new Map<string, AttentionGroup>();
  for (const item of items) {
    const headline = attentionHeadline(item, i18nT);
    const status = attentionStatus(item, i18nT).label;
    const key = JSON.stringify([item.kind, status, headline]);
    const group = groups.get(key);
    if (group) group.items.push(item);
    else groups.set(key, { key, kind: item.kind, headline, items: [item] });
  }
  return [...groups.values()];
}
