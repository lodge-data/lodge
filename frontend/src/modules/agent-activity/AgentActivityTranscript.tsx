import { useEffect, useState } from "react";
import {
  IconAlertTriangle,
  IconChevronDown,
  IconChevronRight,
  IconEye,
  IconPencil,
  IconSearch,
  IconTerminal2,
  IconTool,
} from "@tabler/icons-react";

import { MarkdownText } from "@/components/shared/MarkdownText";
import type { ContentBlock } from "@/hooks/useResearchStream";

import { ActivityCodeBlock } from "./ActivityCodeBlock";
import {
  activityDisplayName,
  activityRowCategory,
  activityRowDetail,
  extractActivityCodeBlock,
  extractActivityPreview,
  isActivityBookkeepingTool,
  summarizeActivityEntry,
  type ActivityRowCategory,
} from "./AgentActivityModel";
import { AgentActivityPreview } from "./AgentActivityPreview";
import { AgentThinkingDisclosure } from "./AgentThinkingDisclosure";
import {
  activityErrorText,
  activityFailed,
  activityIssueText,
  activityNeedsAttention,
} from "./AgentActivityStatus";
import {
  ActivityStatusPill,
  ActivityWorkBadges,
  type ActivityStatus,
} from "./AgentActivityStatusPill";
import { ShellActivityDetails } from "./ShellActivityDetails";
import { useI18n } from "@/lib/i18n";

export { ActivityWorkBadges };

export type ActivityToolEntry = {
  kind: "tool";
  id: string;
  tool: string;
  input?: Record<string, unknown>;
  result?: Record<string, unknown>;
  isError: boolean;
  autoApply?: boolean;
};

export type ActivityEntry =
  | ActivityToolEntry
  | {
      kind: "thinking" | "text";
      id: string;
      text: string;
    }
  | {
      kind: "compact";
      id: string;
      beforeTokens: number | null;
      afterTokens: number | null;
    };

export function AgentActivityTranscript({
  blocks,
  toolInputByCallId,
  humanizeToolName,
  humanizeRunningToolName,
  renderRichResult,
  onAutoApplyCommand,
}: {
  blocks: { block: ContentBlock; index: number }[];
  toolInputByCallId: Map<string, Record<string, unknown>>;
  humanizeToolName: (name: string) => string;
  humanizeRunningToolName?: (name: string) => string;
  renderRichResult?: (entry: ActivityToolEntry) => React.ReactNode;
  onAutoApplyCommand?: (entry: ActivityToolEntry) => void;
}) {
  const entries = buildActivityEntries(blocks, toolInputByCallId);
  return (
    <AgentActivityEntryList
      entries={entries}
      humanizeToolName={humanizeToolName}
      humanizeRunningToolName={humanizeRunningToolName}
      renderRichResult={renderRichResult}
      onAutoApplyCommand={onAutoApplyCommand}
    />
  );
}

export function AgentActivityEntryList({
  entries,
  humanizeToolName,
  humanizeRunningToolName,
  renderRichResult,
  onAutoApplyCommand,
}: {
  entries: ActivityEntry[];
  humanizeToolName: (name: string) => string;
  humanizeRunningToolName?: (name: string) => string;
  renderRichResult?: (entry: ActivityToolEntry) => React.ReactNode;
  onAutoApplyCommand?: (entry: ActivityToolEntry) => void;
}) {
  const { rich: i18nRich, t: i18nT } = useI18n();
  if (entries.length === 0) {
    return null;
  }
  return (
    <div className="space-y-0.5">
      {entries.map((entry) => {
        if (entry.kind === "tool") {
          return (
            <AgentActivityToolRow
              key={entry.id}
              entry={entry}
              humanizeToolName={humanizeToolName}
              humanizeRunningToolName={humanizeRunningToolName}
              renderRichResult={renderRichResult}
              onAutoApplyCommand={onAutoApplyCommand}
            />
          );
        }
        if (entry.kind === "thinking") {
          return (
            <AgentThinkingDisclosure key={entry.id} content={entry.text} />
          );
        }
        if (entry.kind === "compact") {
          const detail =
            entry.beforeTokens != null && entry.afterTokens != null
              ? i18nT(" {before}k → {after}k tokens", {
                  before: Math.round(entry.beforeTokens / 1000),
                  after: Math.round(entry.afterTokens / 1000),
                })
              : "";
          return (
            <div
              key={entry.id}
              className="px-1.5 py-1 text-caption text-muted-foreground"
            >
              {i18nRich(
                "<tag0> Compacted context {value0}: earlier steps summarized to keep the run going</tag0>",
                {
                  value0: detail,
                  tag0: (chunks) => <span>{chunks}</span>,
                },
              )}
            </div>
          );
        }
        return (
          <div
            key={entry.id}
            className="prose prose-sm max-w-none px-1.5 py-1 leading-relaxed text-foreground dark:prose-invert"
          >
            <MarkdownText>{entry.text}</MarkdownText>
          </div>
        );
      })}
    </div>
  );
}

function buildActivityEntries(
  blocks: { block: ContentBlock; index: number }[],
  toolInputByCallId: Map<string, Record<string, unknown>>,
): ActivityEntry[] {
  const entries: ActivityEntry[] = [];
  const toolEntries = new Map<string, ActivityToolEntry>();
  for (const { block, index } of blocks) {
    if (block.type === "tool_start") {
      if (isActivityBookkeepingTool(block.tool)) continue;
      const entry: ActivityToolEntry = {
        kind: "tool",
        id: block.toolCallId || `tool-start-${index}`,
        tool: block.tool,
        input: block.input,
        isError: false,
      };
      toolEntries.set(entry.id, entry);
      entries.push(entry);
      continue;
    }
    if (block.type === "tool_result") {
      if (isActivityBookkeepingTool(block.tool)) continue;
      const id = block.toolCallId || `tool-result-${index}`;
      const existing = toolEntries.get(id);
      if (existing) {
        existing.result = block.result;
        existing.isError = block.isError;
        existing.autoApply = block.autoApply;
      } else {
        entries.push({
          kind: "tool",
          id,
          tool: block.tool,
          input: toolInputByCallId.get(block.toolCallId),
          result: block.result,
          isError: block.isError,
          autoApply: block.autoApply,
        });
      }
      continue;
    }
    if (block.type === "thinking" && block.text.trim()) {
      entries.push({
        kind: "thinking",
        id: `thinking-${index}`,
        text: block.text,
      });
      continue;
    }
    if (block.type === "compact") {
      entries.push({
        kind: "compact",
        id: `compact-${index}`,
        beforeTokens: block.beforeTokens,
        afterTokens: block.afterTokens,
      });
      continue;
    }
    // Live-only markers (phase / tool_pending) surface through the inline
    // status line, never as transcript entries.
    if (block.type === "phase" || block.type === "tool_pending") {
      continue;
    }
    if (block.type === "text" && block.text.trim()) {
      entries.push({ kind: "text", id: `text-${index}`, text: block.text });
    }
  }
  return entries;
}

function StepCategoryIcon({
  category,
  failed,
}: {
  category: ActivityRowCategory;
  failed: boolean;
}) {
  if (failed) {
    return (
      <IconAlertTriangle
        className="h-3.5 w-3.5 shrink-0 text-destructive"
        aria-hidden
      />
    );
  }
  const cls = "h-3.5 w-3.5 shrink-0 text-muted-foreground/80";
  switch (category) {
    case "read":
      return <IconEye className={cls} aria-hidden />;
    case "search":
      return <IconSearch className={cls} aria-hidden />;
    case "command":
      return <IconTerminal2 className={cls} aria-hidden />;
    case "edit":
      return <IconPencil className={cls} aria-hidden />;
    default:
      return <IconTool className={cls} aria-hidden />;
  }
}

function AgentActivityToolRow({
  entry,
  humanizeToolName,
  humanizeRunningToolName,
  renderRichResult,
  onAutoApplyCommand,
}: {
  entry: ActivityToolEntry;
  humanizeToolName: (name: string) => string;
  humanizeRunningToolName?: (name: string) => string;
  renderRichResult?: (entry: ActivityToolEntry) => React.ReactNode;
  onAutoApplyCommand?: (entry: ActivityToolEntry) => void;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const isShell = entry.tool === "execute_shell";
  const category = activityRowCategory(entry.tool, entry.input);
  const codeBlock = isShell
    ? null
    : extractActivityCodeBlock(entry.tool, entry.input, entry.result);
  const preview = entry.result ? extractActivityPreview(entry.result) : null;
  const summary = isShell
    ? null
    : summarizeActivityEntry(entry, humanizeToolName);
  const richResult = entry.result ? renderRichResult?.(entry) : null;
  const needsAttention = activityNeedsAttention(entry);
  const issueText = activityIssueText(entry);
  const status: ActivityStatus = !entry.result
    ? "running"
    : entry.result.retryable === true
      ? "retrying"
      : activityFailed(entry)
        ? "failed"
        : needsAttention
          ? "attention"
          : "done";

  useEffect(() => {
    if (!entry.result || needsAttention || entry.autoApply !== true) return;
    onAutoApplyCommand?.(entry);
  }, [entry, needsAttention, onAutoApplyCommand]);

  const shellResult = isShell ? (
    <ShellActivityDetails input={entry.input} result={entry.result} />
  ) : null;
  const body =
    shellResult ??
    richResult ??
    (preview ? <AgentActivityPreview preview={preview} /> : null);
  const hasBody = Boolean(codeBlock || body);
  const hasDetails = Boolean(
    summary || hasBody || (needsAttention && entry.result),
  );
  const title = activityDisplayName(
    entry.tool,
    entry.input,
    entry.result
      ? humanizeToolName
      : (humanizeRunningToolName ?? humanizeToolName),
  );
  const inlineDetail = activityRowDetail(entry.tool, entry.input);
  const showMonoDetail = category === "command" || isShell;

  const rowContent = (
    <>
      <StepCategoryIcon category={category} failed={status === "failed"} />
      <span
        className={`min-w-0 truncate text-xs font-medium ${
          status === "running"
            ? "lodge-thinking-shimmer text-foreground"
            : status === "failed"
              ? "text-destructive"
              : "text-foreground/90"
        } ${inlineDetail ? "shrink-0 max-w-[52%]" : "flex-1"}`}
      >
        {title}
      </span>
      {inlineDetail ? (
        <span
          className={`min-w-0 flex-1 truncate text-muted-foreground/80 ${
            showMonoDetail ? "font-mono text-[11px]" : "text-xs"
          }`}
        >
          {inlineDetail}
        </span>
      ) : null}
      <ActivityStatusPill status={status} />
      {hasDetails ? (
        expanded ? (
          <IconChevronDown
            className="h-3 w-3 shrink-0 text-muted-foreground/70"
            aria-hidden
          />
        ) : (
          <IconChevronRight
            className="h-3 w-3 shrink-0 text-muted-foreground/60 opacity-0 transition-opacity group-hover/step:opacity-100"
            aria-hidden
          />
        )
      ) : null}
    </>
  );

  return (
    <div
      className="min-w-0"
      data-activity-status={
        status === "failed"
          ? "error"
          : status === "attention" || status === "retrying"
            ? "attention"
            : undefined
      }
    >
      {hasDetails ? (
        <button
          type="button"
          onClick={() => setExpanded((current) => !current)}
          aria-expanded={expanded}
          aria-label={
            expanded
              ? i18nT("Collapse tool details")
              : i18nT("Expand tool details")
          }
          className="group/step flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left transition-colors hover:bg-muted/60"
        >
          {rowContent}
        </button>
      ) : (
        <div className="flex min-w-0 items-center gap-2 px-1.5 py-1">
          {rowContent}
        </div>
      )}

      {expanded && hasDetails ? (
        <div className="ml-2.5 mt-0.5 mb-2 space-y-2 border-l border-border/60 pl-3">
          {summary ? (
            <p
              className={`text-xs leading-snug ${
                needsAttention
                  ? "whitespace-pre-wrap break-words text-muted-foreground"
                  : "line-clamp-3 text-muted-foreground"
              }`}
            >
              {summary}
            </p>
          ) : null}

          {codeBlock ? (
            <ActivityCodeBlock
              code={codeBlock.code}
              language={codeBlock.language}
            />
          ) : null}

          {body}

          {needsAttention && entry.result && !summary ? (
            <div className="rounded-md bg-muted/40 px-2.5 py-1.5 text-xs break-words text-muted-foreground">
              {issueText ?? activityErrorText(entry.result)}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
