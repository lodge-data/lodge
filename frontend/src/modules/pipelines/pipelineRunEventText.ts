/** Plain-language lines for persisted pipeline run events. */

import { defineSourceText, getActiveLocale } from "@/lib/i18n";
import { safeErrorMessage } from "@/lib/errorDisplay";

import type { ManagedPipelineRunEventRead } from "./api";
import { isRunContentWithheldReason } from "./managedPipelineRunsApi";
import { withheldEventText } from "./runWithheldText";

export function formatEventMessage(event: ManagedPipelineRunEventRead): string {
  const payload = event.payload ?? {};
  const withheld = payload.content_withheld_reason;
  if (isRunContentWithheldReason(withheld)) {
    const status = event.kind.split(".")[1] ?? event.kind;
    return withheldEventText(withheld, status);
  }
  if (event.kind === "run.started") {
    const reason =
      typeof payload.trigger_reason === "string"
        ? payload.trigger_reason
        : null;
    return reason
      ? defineSourceText("started - {value0}", { value0: reason })
      : defineSourceText("started");
  }
  if (event.kind === "run.succeeded") return defineSourceText("run succeeded");
  if (event.kind === "run.failed") {
    const summary =
      typeof payload.terminal_error_summary === "string"
        ? payload.terminal_error_summary
        : null;
    return summary
      ? defineSourceText("run failed: {value0}", { value0: safeErrorMessage(summary) })
      : defineSourceText("run failed");
  }
  if (event.kind === "run.cancelled") return defineSourceText("run cancelled");
  if (event.kind === "node.started") {
    const nodeType =
      typeof payload.node_type === "string" ? payload.node_type : null;
    const attempt =
      typeof payload.attempt === "number" ? payload.attempt : null;
    return nodeType
      ? defineSourceText("started{value0} - {value1}", {
          value0:
            attempt && attempt > 1
              ? defineSourceText(" (attempt {attempt})", { attempt })
              : "",
          value1: nodeType,
        })
      : defineSourceText("started");
  }
  if (event.kind === "node.progress") {
    const label =
      typeof payload.phase_label === "string" ? payload.phase_label : null;
    const counts =
      payload.counts && typeof payload.counts === "object"
        ? formatCountsSummary(payload.counts as Record<string, unknown>)
        : "";
    const message =
      typeof payload.message === "string" ? payload.message : null;
    return (
      [label, counts, message].filter(Boolean).join(" - ") ||
      defineSourceText("progress updated")
    );
  }
  if (event.kind === "node.succeeded") {
    const counts = payload.counts;
    if (counts && typeof counts === "object") {
      const summary = formatCountsSummary(counts as Record<string, unknown>);
      return summary
        ? defineSourceText("succeeded - {value0}", { value0: summary })
        : defineSourceText("succeeded");
    }
    return defineSourceText("succeeded");
  }
  if (event.kind === "node.failed") {
    const message =
      typeof payload.message === "string" ? payload.message : null;
    return message
      ? defineSourceText("failed: {value0}", { value0: safeErrorMessage(message) })
      : defineSourceText("failed");
  }
  if (event.kind === "node.skipped" || event.kind === "node.cancelled") {
    const reason = typeof payload.reason === "string" ? payload.reason : null;
    const status = event.kind.split(".")[1] ?? event.kind;
    return reason ? `${status}: ${reason}` : status;
  }
  return event.kind;
}

function formatCountsSummary(counts: Record<string, unknown>): string {
  const labels: Record<string, string> = {
    entity_count: defineSourceText("entities"),
    failed_files: defineSourceText("failed"),
    processed_files: defineSourceText("processed"),
    row_count: defineSourceText("rows"),
    skipped_files: defineSourceText("skipped"),
  };
  return [
    "row_count",
    "entity_count",
    "processed_files",
    "skipped_files",
    "failed_files",
  ]
    .flatMap((key) => {
      const value = counts[key];
      return typeof value === "number" && value > 0
        ? [`${value.toLocaleString(getActiveLocale())} ${labels[key] ?? key}`]
        : [];
    })
    .join(" - ");
}

export function formatTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString(getActiveLocale());
  } catch {
    return iso;
  }
}
