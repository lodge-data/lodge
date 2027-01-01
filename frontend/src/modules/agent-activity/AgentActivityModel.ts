import type { LocalizedText } from "@/lib/i18n";
import { defineText, localizeText } from "@/lib/i18n";
import {
  activityErrorText,
  activityIssueText,
  activityNeedsAttention,
} from "./AgentActivityStatus";
import {
  formatActivityValue,
  isTrivialActivityStatus,
} from "./AgentActivityPreviewModel";
import { parseShellActivityTitle } from "./ShellActivityParser";

export {
  extractActivityPreview,
  formatActivityValue,
} from "./AgentActivityPreviewModel";
export type { ActivityPreviewData } from "./AgentActivityPreviewModel";

export {
  activityErrorText,
  activityIssueText,
  activityNeedsAttention,
} from "./AgentActivityStatus";
export { activityFailed } from "./AgentActivityStatus";
export { parseShellActivityTitle } from "./ShellActivityParser";

/** Operator-facing labels for agent tool names; unknown tools fall back
 * to a cleaned, capitalized form of the identifier. */
const TOOL_LABELS: Record<string, LocalizedText> = {
  create_goal: defineText("Started task"),
  update_goal: defineText("Finished task"),
  update_plan: defineText("Updated plan"),
  get_project_overview: defineText("Checked project overview"),
  search_project_assets: defineText("Searched project"),
  traverse_ontology: defineText("Followed relationships"),
  query_project_sql: defineText("Queried project data"),
  tool_search: defineText("Found tools"),
  list_documents: defineText("Checked documents"),
  search_documents: defineText("Searched documents"),
  get_chunk_context: defineText("Read evidence"),
  query_workflow_automation: defineText("Checked pipelines"),
  control_workflow_automation: defineText("Updated pipeline"),
  query_ontology_workspace: defineText("Checked data map"),
  control_ontology_workspace: defineText("Edited data map"),
  load_records: defineText("Loaded records"),
  build_workspace_asset: defineText("Updated workspace"),
  control_document_workspace: defineText("Read document"),
  query_network_workspace: defineText("Checked network"),
  query_ontology: defineText("Checked ontology"),
  query_publications: defineText("Checked publications"),
  query_app_workspace: defineText("Checked app"),
  control_app_workspace: defineText("Edited app"),
  execute_shell: defineText("Ran shell command"),
};

export function humanizeToolName(name: string): string {
  const label = TOOL_LABELS[name];
  if (label) return localizeText(label);
  if (!name) return "Tool";
  const cleaned = name.replace(/_/g, " ").replace(/-/g, " ").trim();
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

export function semanticActivityTitle(
  tool: string,
  input?: Record<string, unknown>,
): string | null {
  if (tool !== "execute_shell" || typeof input?.command !== "string") {
    return null;
  }
  return parseShellActivityTitle(input.command);
}

export function activityDisplayName(
  tool: string,
  input: Record<string, unknown> | undefined,
  fallback: (name: string) => string,
): string {
  return semanticActivityTitle(tool, input) ?? fallback(tool);
}

export type ActivityCodeBlockData = { code: string; language?: string };

/**
 * Pull a code/SQL/script snippet out of a tool's input or result and infer a
 * highlight language from the tool and the key it was found under, so the chat
 * can render it as a proper syntax-highlighted block instead of paragraph text.
 */
export function extractActivityCodeBlock(
  tool: string,
  input?: Record<string, unknown>,
  result?: Record<string, unknown>,
): ActivityCodeBlockData | null {
  return codeBlockFrom(tool, input) ?? codeBlockFrom(tool, result);
}

// Authoritative keys carry a trustworthy language; generic keys leave language
// undefined so the renderer detects it from the content (a SQL query stored
// under a generic ``code`` key must not be mislabelled as Python). A field
// literally named ``sql`` always holds SQL (query_project_sql,
// exec_project_sql, run_python stage_query), while ``query`` is always a plain
// search string (search_documents, query_publications, ...) and must never be
// labelled or highlighted as SQL.
const CODE_KEYS: Array<{ key: string; language?: string }> = [
  { key: "sql", language: "sql" },
  { key: "command", language: "bash" },
  { key: "query", language: "query" },
  { key: "python", language: "python" },
  { key: "source_code" },
  { key: "code" },
  { key: "script" },
];

// Per-tool overrides for generic keys whose language the tool determines:
// run_python's ``code`` is always Python, so content sniffing is unnecessary.
const TOOL_CODE_LANGUAGES: Record<string, Record<string, string>> = {
  run_python: { code: "python" },
};

function codeBlockFrom(
  tool: string,
  value?: Record<string, unknown>,
): ActivityCodeBlockData | null {
  if (!value) return null;
  for (const { key, language } of CODE_KEYS) {
    const raw = value[key];
    if (typeof raw === "string" && raw.trim()) {
      return {
        code: raw,
        language: TOOL_CODE_LANGUAGES[tool]?.[key] ?? language,
      };
    }
  }
  const payload = value.payload;
  if (payload && typeof payload === "object" && !Array.isArray(payload)) {
    const nested = codeBlockFrom(tool, payload as Record<string, unknown>);
    if (nested) return nested;
  }
  const operations = value.operations;
  if (Array.isArray(operations)) {
    const blocks = operations
      .flatMap((operation) =>
        operation && typeof operation === "object" && !Array.isArray(operation)
          ? [codeBlockFrom(tool, operation as Record<string, unknown>)]
          : [],
      )
      .filter((block): block is ActivityCodeBlockData => Boolean(block));
    if (blocks.length > 0) {
      return {
        code: blocks.map((block) => block.code).join("\n\n"),
        language: blocks[0].language,
      };
    }
  }
  return null;
}

export function summarizeActivityEntry(
  entry: {
    input?: Record<string, unknown>;
    result?: Record<string, unknown>;
    isError: boolean;
  },
  humanizeToolName: (name: string) => string,
): string | null {
  const issueText = activityIssueText(entry);
  if (issueText) return issueText;
  if (entry.result) {
    const error = activityErrorText(entry.result);
    if (entry.isError && error) return error;
    const resultSummary = summarizePayload(entry.result);
    if (resultSummary) return resultSummary;
  }
  if (entry.input) {
    const action = stringField(entry.input.action);
    const inputSummary = summarizePayload(entry.input);
    if (action && inputSummary)
      return `${humanizeToolName(action)} · ${inputSummary}`;
    return inputSummary;
  }
  return null;
}

export interface ActivityWorkStep {
  tool: string;
  input?: Record<string, unknown>;
  result?: Record<string, unknown>;
  isError: boolean;
}

export interface ActivityWorkSummary {
  stepCount: number;
  /** Hard failures: tool results flagged ``isError``. */
  errorCount: number;
  /** Soft failures: blocked / error-text results that are not hard errors. */
  attentionCount: number;
  /** Humanized name of the last non-bookkeeping tool the agent ran. */
  lastActionLabel: string | null;
}

// Plan/goal updates are bookkeeping, not work: "Updated plan" as the last
// action of a 68-step run tells the operator nothing about what the run did.
const BOOKKEEPING_TOOLS = new Set([
  "create_goal",
  "update_goal",
  "update_plan",
  "query_workflow_automation",
]);

export function isActivityBookkeepingTool(tool: string): boolean {
  return BOOKKEEPING_TOOLS.has(tool);
}

/**
 * Collapse a work group's tool steps into the scannable signal a collapsed
 * summary chip needs: how many steps ran, how many failed (red) or need
 * attention (amber), and what the agent last meaningfully did.
 */
export function summarizeActivityWork(
  steps: ActivityWorkStep[],
  humanizeToolName: (name: string) => string,
): ActivityWorkSummary {
  const workSteps = steps.filter(
    (step) => !isActivityBookkeepingTool(step.tool),
  );
  let errorCount = 0;
  let attentionCount = 0;
  const lastRecoveryIndex = workSteps.findLastIndex((step) =>
    step.isError ? false : activityRecoveredEarlierAttention(step.result),
  );
  for (const [index, step] of workSteps.entries()) {
    if (step.isError) errorCount++;
    else if (index > lastRecoveryIndex && activityNeedsAttention(step)) {
      attentionCount++;
    }
  }
  const lastMeaningful = workSteps.at(-1);
  return {
    stepCount: workSteps.length,
    errorCount,
    attentionCount,
    lastActionLabel: lastMeaningful
      ? activityDisplayName(
          lastMeaningful.tool,
          lastMeaningful.input,
          humanizeToolName,
        )
      : null,
  };
}

function activityRecoveredEarlierAttention(
  result?: Record<string, unknown>,
): boolean {
  if (!result) return false;
  if (result.render_hint === "pipeline_generated_workflow") return true;
  const goal = result.goal;
  return (
    typeof goal === "object" &&
    goal !== null &&
    !Array.isArray(goal) &&
    (goal as Record<string, unknown>).status === "complete"
  );
}

function summarizePayload(payload: Record<string, unknown>): string | null {
  if (payload.blocked === true) {
    const message = stringField(payload.message) ?? stringField(payload.error);
    return message
      ? `Needs review: ${message}`
      : "Needs review before continuing.";
  }
  const message = stringField(payload.message);
  if (message) return message;
  const preferred: string[] = [];
  for (const key of [
    "summary",
    "description",
    "status",
    "name",
    "title",
    "display_name",
  ]) {
    const value = payload[key];
    if (typeof value !== "string" || !value.trim()) continue;
    // Bare acknowledgements like "ok"/"started" add no operator value.
    if (key === "status" && isTrivialActivityStatus(value)) {
      continue;
    }
    preferred.push(`${key.replace(/_/g, " ")}: ${value.trim()}`);
  }
  for (const key of [
    "row_count",
    "page_count",
    "output_count",
    "replacements_count",
    "node_count",
    "edge_count",
    "size_bytes",
  ]) {
    const value = payload[key];
    if (typeof value === "number") {
      preferred.push(
        `${key.replace(/_/g, " ")}: ${formatActivityValue(key, value)}`,
      );
    }
  }
  for (const key of ["workspace", "asset", "document", "table", "workflow"]) {
    const nested = payload[key];
    if (!nested || typeof nested !== "object" || Array.isArray(nested))
      continue;
    const record = nested as Record<string, unknown>;
    const label =
      stringField(record.name) ??
      stringField(record.title) ??
      stringField(record.display_name);
    if (label) preferred.push(`${key}: ${label}`);
  }
  if (preferred.length > 0) return preferred.slice(0, 4).join(" · ");
  return null;
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

export type ActivityRowCategory = "read" | "search" | "command" | "edit" | "tool";

export function activityRowCategory(
  tool: string,
  input?: Record<string, unknown>,
): ActivityRowCategory {
  if (tool === "execute_shell") {
    const title = parseShellActivityTitle(
      typeof input?.command === "string" ? input.command : "",
    )?.toLowerCase();
    if (title?.startsWith("search")) return "search";
    if (
      title?.startsWith("read") ||
      title?.startsWith("inspect") ||
      title?.startsWith("list")
    ) {
      return "read";
    }
    if (
      title?.startsWith("create") ||
      title?.startsWith("update") ||
      title?.startsWith("edit")
    ) {
      return "edit";
    }
    return "command";
  }
  if (tool === "run_python" || tool === "query_project_sql" || tool === "exec_project_sql") {
    return "command";
  }
  if (
    tool.startsWith("search_") ||
    tool === "tool_search" ||
    tool === "traverse_ontology"
  ) {
    return "search";
  }
  if (
    tool.startsWith("query_") ||
    tool.startsWith("list_") ||
    tool.startsWith("get_") ||
    tool === "control_document_workspace"
  ) {
    return "read";
  }
  if (
    tool.startsWith("control_") ||
    tool.startsWith("build_") ||
    tool.startsWith("create_") ||
    tool.startsWith("update_") ||
    tool.startsWith("edit_")
  ) {
    return "edit";
  }
  return "tool";
}

/** Compact single-line target/argument preview shown beside a tool row label. */
export function activityRowDetail(
  tool: string,
  input?: Record<string, unknown>,
): string | null {
  if (!input) return null;
  if (tool === "execute_shell" && typeof input.command === "string") {
    const first = input.command
      .split("\n")
      .map((line) => line.trim())
      .find((line) => line.length > 0 && !line.startsWith("#"));
    return first ? first.slice(0, 140) : null;
  }
  for (const key of [
    "path",
    "file_path",
    "filename",
    "query",
    "workspace_name",
    "name",
    "title",
    "action",
    "sql",
  ]) {
    const value = stringField(input[key]);
    if (!value) continue;
    // Actions are machine names such as "native_replace"; show them as words.
    const text = key === "action" ? value.replace(/_/g, " ") : value;
    return text.replace(/\s+/g, " ").slice(0, 120);
  }
  return null;
}

/**
 * Natural, scannable rollup sentence for a collapsed work group, matching the
 * quiet single-line summary used by modern agent chats (e.g. "Ran 3 commands
 * and read 4 items").
 */
export function summarizeActivityRollup(
  steps: ActivityWorkStep[],
  humanize: (name: string) => string,
): string | null {
  const workSteps = steps.filter(
    (step) => !isActivityBookkeepingTool(step.tool),
  );
  if (workSteps.length === 0) return null;
  if (workSteps.length === 1) {
    const only = workSteps[0];
    return activityDisplayName(only.tool, only.input, humanize);
  }
  const counts: Record<ActivityRowCategory, number> = {
    command: 0,
    read: 0,
    search: 0,
    edit: 0,
    tool: 0,
  };
  for (const step of workSteps) {
    counts[activityRowCategory(step.tool, step.input)] += 1;
  }
  const parts: string[] = [];
  if (counts.edit > 0) {
    parts.push(
      counts.edit === 1 ? "updated 1 item" : `updated ${counts.edit} items`,
    );
  }
  if (counts.command > 0) {
    parts.push(
      counts.command === 1
        ? "ran 1 command"
        : `ran ${counts.command} commands`,
    );
  }
  if (counts.read > 0) {
    parts.push(
      counts.read === 1 ? "inspected 1 item" : `inspected ${counts.read} items`,
    );
  }
  if (counts.search > 0) {
    parts.push(
      counts.search === 1
        ? "ran 1 search"
        : `ran ${counts.search} searches`,
    );
  }
  if (counts.tool > 0) {
    parts.push(
      counts.tool === 1
        ? "performed 1 other action"
        : `performed ${counts.tool} other actions`,
    );
  }
  if (parts.length === 0) return null;
  const sentence =
    parts.length === 1
      ? parts[0]
      : parts.length === 2
        ? `${parts[0]} and ${parts[1]}`
        : `${parts.slice(0, -1).join(", ")}, and ${parts[parts.length - 1]}`;
  return sentence.charAt(0).toUpperCase() + sentence.slice(1);
}
