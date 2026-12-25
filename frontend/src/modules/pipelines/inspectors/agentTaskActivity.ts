import type {
  ActivityEntry,
  ActivityToolEntry,
} from "@/modules/agent-activity/AgentActivityTranscript";

import type { ManagedPipelineRunEventRead } from "../api";

export function pipelineActivityEntries(
  events: ManagedPipelineRunEventRead[],
): ActivityEntry[] {
  const entries: ActivityEntry[] = [];
  const entriesByToolCallId = new Map<string, ActivityToolEntry>();
  for (const event of events) {
    if (event.kind !== "node.progress") continue;
    const details = eventDetails(event);
    const tool = stringField(details.tool);
    const eventType = stringField(details.event_type);
    if (!tool) {
      const label = eventLabel(event);
      if (label && !isGenericAgentNoise(label)) {
      entries.push({ kind: "text", id: event.id, text: label });
      }
      continue;
    }
    const toolCallId = stringField(details.tool_call_id) ?? event.id;
    if (eventType === "tool_start") {
      const entry: ActivityToolEntry = {
        kind: "tool",
        id: toolCallId,
        tool,
        input: payloadFromDetails(details, "input_summary", tool),
        isError: false,
      };
      entriesByToolCallId.set(toolCallId, entry);
      entries.push(entry);
      continue;
    }
    if (eventType === "tool_result") {
      const existing = entriesByToolCallId.get(toolCallId);
      const result = payloadFromDetails(details, "result_summary", tool);
      if (existing) {
        existing.result = result;
        existing.isError = details.is_error === true;
      } else {
        entries.push({
          kind: "tool",
          id: toolCallId,
          tool,
          result,
          isError: details.is_error === true,
        });
      }
      continue;
    }
    const label = eventLabel(event);
    entries.push({
      kind: "tool",
      id: toolCallId,
      tool,
      result: label ? { message: label } : undefined,
      isError: false,
    });
  }
  return dedupeActivityEntries(entries);
}

export function latestActivityToolEntry(
  entries: ActivityEntry[],
): ActivityToolEntry | undefined {
  return [...entries]
    .reverse()
    .find((entry): entry is ActivityToolEntry => entry.kind === "tool");
}

export function activityToolSummary(entry: ActivityToolEntry): string | null {
  const payload = entry.result ?? entry.input;
  if (!payload) return null;
  const message = stringField(payload.message);
  if (message) return message;
  const status = stringField(payload.status);
  if (status) return status;
  return null;
}

function payloadFromDetails(
  details: Record<string, unknown>,
  summaryKey: "input_summary" | "result_summary",
  tool: string,
): Record<string, unknown> {
  const payload: Record<string, unknown> = {};
  const previewKey =
    summaryKey === "input_summary" ? "input_preview" : "result_preview";
  const payloadPreview = details[previewKey];
  if (
    payloadPreview &&
    typeof payloadPreview === "object" &&
    !Array.isArray(payloadPreview)
  ) {
    Object.assign(payload, filterActivityPayloadPreview(payloadPreview));
  }
  const summary = stringField(details[summaryKey]);
  const parsedSummary = summary ? parseSummaryPayload(summary) : null;
  if (parsedSummary && !structuredActivityTool(tool, payload)) {
    Object.assign(payload, filterActivityPayloadPreview(parsedSummary));
    if (typeof payload.reason === "string" && !payload.message) {
      payload.message = payload.reason;
    }
  } else if (summary && !structuredActivityTool(tool, payload)) {
    payload.message = summary;
  }
  const code = stringField(details.code);
  if (code) payload.code = code;
  const preview = details.preview;
  if (preview && typeof preview === "object" && !Array.isArray(preview)) {
    const previewRecord = preview as Record<string, unknown>;
    if (previewRecord.kind === "text" && typeof previewRecord.text === "string") {
      payload.workspace = { materialized_text: previewRecord.text };
    } else {
      Object.assign(payload, previewRecord);
    }
  }
  const resultKind = stringField(details.result_kind);
  if (resultKind) payload.render_hint = resultKind;
  return payload;
}

function parseSummaryPayload(summary: string): Record<string, unknown> | null {
  const trimmed = summary.trim();
  if (!trimmed.startsWith("{") || !trimmed.endsWith("}")) return null;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    return null;
  }
  return null;
}

function structuredActivityTool(
  tool: string,
  payload: Record<string, unknown>,
): boolean {
  if (tool === "update_plan" && payload.plan) return true;
  if ((tool === "create_goal" || tool === "update_goal") && payload.goal) return true;
  return false;
}

const ACTIVITY_PREVIEW_DROP_KEYS = new Set([
  "active_tab_id",
  "asset_id",
  "conversation_id",
  "definition_id",
  "id",
  "payload",
  "project_id",
  "provenance_records",
  "raw_event",
  "rows",
  "source_refs",
  "tenant_id",
  "workflow_id",
]);

function filterActivityPayloadPreview(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const result: Record<string, unknown> = {};
  for (const [key, raw] of Object.entries(value)) {
    if (
      ACTIVITY_PREVIEW_DROP_KEYS.has(key) ||
      key.endsWith("_id") ||
      key.endsWith("_ids") ||
      key.startsWith("_")
    ) {
      continue;
    }
    result[key] = raw;
  }
  return result;
}

function dedupeActivityEntries(entries: ActivityEntry[]): ActivityEntry[] {
  const deduped: ActivityEntry[] = [];
  for (const entry of entries) {
    const previous = deduped.at(-1);
    if (
      previous?.kind === entry.kind &&
      previous.kind === "text" &&
      entry.kind === "text" &&
      previous.text === entry.text
    ) {
      continue;
    }
    if (
      previous?.kind === "tool" &&
      entry.kind === "tool" &&
      previous.tool === entry.tool &&
      activityToolSummary(previous) === activityToolSummary(entry)
    ) {
      continue;
    }
    deduped.push(entry);
  }
  return deduped;
}

function eventDetails(event: ManagedPipelineRunEventRead): Record<string, unknown> {
  const details = event.payload?.details;
  return details && typeof details === "object" && !Array.isArray(details)
    ? (details as Record<string, unknown>)
    : {};
}

function eventLabel(event: ManagedPipelineRunEventRead): string | null {
  const phase = stringField(event.payload?.phase_label);
  const message = stringField(event.payload?.message);
  return phase ?? message;
}

function isGenericAgentNoise(label: string): boolean {
  return new Set([
    "agent is working",
    "is working",
    "the work",
    "working",
    "working on this step",
    "preparing the next step",
    "planning the work",
    "updated the draft",
    "running step",
  ]).has(label.toLowerCase());
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}
