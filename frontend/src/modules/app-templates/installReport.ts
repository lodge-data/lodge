/**
 * Plain-language reading of an install report and the route that starts the
 * fit pass.
 */

import { defineText, type LocalizedText } from "@/lib/i18n";

/** Label per ``created`` key, singular and plural. */
const CREATED_LABELS: Record<string, [LocalizedText, LocalizedText]> = {
  entity_types: [defineText("record type"), defineText("record types")],
  relationship_types: [defineText("link type"), defineText("link types")],
  functions: [defineText("function"), defineText("functions")],
  agent_tasks: [defineText("agent task"), defineText("agent tasks")],
  connectors: [defineText("connector"), defineText("connectors")],
  pipelines: [defineText("pipeline"), defineText("pipelines")],
  operation_types: [defineText("action"), defineText("actions")],
  rules: [defineText("rule"), defineText("rules")],
  apps: [defineText("app"), defineText("apps")],
};

const CREATED_ORDER = Object.keys(CREATED_LABELS);

interface CreatedLine {
  key: string;
  count: number;
  /** A known label, or the server's key read as words. */
  label: LocalizedText | string;
}

/** Every created kind with a count above zero, in a stable order. Keys the
 *  client does not know still show, read as words, so nothing is hidden. */
export function createdLines(created: Record<string, number>): CreatedLine[] {
  const keys = Object.keys(created)
    .filter((key) => created[key] > 0)
    .sort((a, b) => {
      const ia = CREATED_ORDER.indexOf(a);
      const ib = CREATED_ORDER.indexOf(b);
      return (
        (ia < 0 ? CREATED_ORDER.length : ia) -
          (ib < 0 ? CREATED_ORDER.length : ib) || a.localeCompare(b)
      );
    });
  return keys.map((key) => {
    const count = created[key];
    const labels = CREATED_LABELS[key];
    return {
      key,
      count,
      label: labels ? labels[count === 1 ? 0 : 1] : key.replaceAll("_", " "),
    };
  });
}

const NEEDS_FIT_KINDS: Record<string, LocalizedText> = {
  "operation type": defineText("Action"),
  rule: defineText("Rule"),
  function: defineText("Function"),
  "agent task": defineText("Agent task"),
  pipeline: defineText("Pipeline"),
};

export function needsFitKindLabel(kind: string): LocalizedText | string {
  return NEEDS_FIT_KINDS[kind] ?? kind.charAt(0).toUpperCase() + kind.slice(1);
}

/** The server names what is missing in schema words ("entity type deal
 *  (skipped)"). Product language calls them record types, link types and
 *  actions; the names themselves are kept whole. */
export function plainMissing(missing: string): string {
  return missing
    .replace(/\bentity types?\b/g, (word) =>
      word.endsWith("s") ? "record types" : "record type",
    )
    .replace(/\brelationship types?\b/g, (word) =>
      word.endsWith("s") ? "link types" : "link type",
    )
    .replace(/\boperation types?\b/g, (word) =>
      word.endsWith("s") ? "actions" : "action",
    );
}

/** The research conversation for the installed app with the full fit prompt
 *  queued as its first message. The prompt is encoded whole: ResearchView
 *  reads ``?q=`` once and sends it as typed. */
export function fitConversationPath(
  conversation: { id: string; project_id: string },
  fitPrompt: string,
): string {
  return (
    `/projects/${conversation.project_id}/research` +
    `?conversation=${encodeURIComponent(conversation.id)}` +
    `&agent=closed&q=${encodeURIComponent(fitPrompt)}`
  );
}
