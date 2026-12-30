import { useCallback, useEffect, useRef, useState } from "react";
import {
  IconChevronDown,
  IconChevronRight,
  IconTerminal2,
  IconTool,
} from "@tabler/icons-react";

import type { ContentBlock } from "@/hooks/useResearchStream";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";
import {
  ActivityWorkBadges,
  AgentActivityTranscript,
} from "@/modules/agent-activity/AgentActivityTranscript";
import { summarizeActivityRollup } from "@/modules/agent-activity/AgentActivityModel";

import { renderChatActivityRichResult } from "./ChatActivityRichResult";
import {
  humanizeToolName,
  humanizeLiveToolName,
  latestPagePreviews,
  describeAgentStatusAtElapsed,
  summarizeWorkGroupBlocks,
  type AgentStatusSummary,
} from "./ChatActivityModel";
import {
  formatAgentStatusElapsed,
  useAgentStatusElapsed,
} from "./useAgentStatusElapsed";
import { useI18n } from "@/lib/i18n";
import { ActionReceiptCard } from "./ActionReceiptCard";
import { actionReceiptsFromBlocks } from "./actionReceipts";

const APPLIED_WORKSPACE_COMMANDS = new Set<string>();

export function ToolGroup({
  blocks,
  toolInputByCallId,
  liveStatus,
  onExpand,
  onWorkspaceCommand,
  projectId,
  openWhileWorking = false,
}: {
  blocks: { block: ContentBlock; index: number }[];
  toolInputByCallId: Map<string, Record<string, unknown>>;
  liveStatus?: AgentStatusSummary | null;
  onExpand?: (type: WorkspaceType, data: Record<string, unknown>) => void;
  // Stop now lives in the composer; kept in the type so existing callers that
  // still pass it type-check, but the activity row no longer renders a stop.
  onStop?: () => void;
  onWorkspaceCommand?: (command: Record<string, unknown>) => void;
  projectId: string | null;
  /** Lists the steps while they happen and folds them once the group is done. */
  openWhileWorking?: boolean;
}) {
  const { t: i18nT } = useI18n();
  // What the reader chose wins over the default.
  const [chosen, setChosen] = useState<boolean | null>(null);
  const expanded = chosen ?? (openWhileWorking && Boolean(liveStatus));
  useEffect(() => {
    if (!onWorkspaceCommand) return;
    for (const { block, index } of blocks) {
      if (
        block.type !== "tool_result" ||
        block.isError ||
        block.autoApply !== true ||
        !block.result?.command
      ) {
        continue;
      }
      const id = block.toolCallId || `${block.tool}-${index}`;
      if (APPLIED_WORKSPACE_COMMANDS.has(id)) continue;
      APPLIED_WORKSPACE_COMMANDS.add(id);
      onWorkspaceCommand(block.result.command as Record<string, unknown>);
    }
  }, [blocks, onWorkspaceCommand]);

  const renderedBlocks = (
    <AgentActivityTranscript
      blocks={blocks}
      toolInputByCallId={toolInputByCallId}
      humanizeToolName={humanizeToolName}
      humanizeRunningToolName={humanizeLiveToolName}
      renderRichResult={(entry) =>
        renderChatActivityRichResult({ entry, onExpand })
      }
      onAutoApplyCommand={(entry) => {
        if (entry.isError || entry.autoApply !== true || !onWorkspaceCommand)
          return;
        const result = entry.result;
        if (!result?.command) return;
        if (APPLIED_WORKSPACE_COMMANDS.has(entry.id)) return;
        APPLIED_WORKSPACE_COMMANDS.add(entry.id);
        onWorkspaceCommand(result.command as Record<string, unknown>);
      }}
    />
  );

  const workSummary = summarizeWorkGroupBlocks(
    blocks.map(({ block }) => block),
  );
  const workSteps = blocks.flatMap(({ block }) =>
    block.type === "tool_result"
      ? [
          {
            tool: block.tool,
            input: toolInputByCallId.get(block.toolCallId),
            result: block.result,
            isError: block.isError,
          },
        ]
      : [],
  );
  const rollupLabel = summarizeActivityRollup(workSteps, humanizeToolName);
  const renderEvidence = latestPagePreviews(blocks.map(({ block }) => block));
  if (workSummary.stepCount === 0 && !liveStatus) {
    return renderedBlocks;
  }
  const latestNarration = [...blocks]
    .reverse()
    .map(({ block }) =>
      block.type === "text" && typeof block.text === "string"
        ? block.text.trim()
        : "",
    )
    .find((text) => text.length > 0);
  const hasAttention =
    workSummary.errorCount > 0 || workSummary.attentionCount > 0;
  const visibleStepCount = workSummary.stepCount;
  const actionReceipts = actionReceiptsFromBlocks(blocks);

  return (
    <div className="min-w-0 py-0.5 text-xs">
      <button
        type="button"
        onClick={() => setChosen(!expanded)}
        aria-expanded={expanded}
        className={
          liveStatus
            ? "group/work block w-full min-w-0 text-left"
            : "group/work flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
        }
      >
        {liveStatus ? (
          <InlineAgentWorkStatus
            status={liveStatus}
            expanded={expanded}
            stepCount={visibleStepCount}
          />
        ) : (
          <>
            <IconTool
              className="h-3.5 w-3.5 shrink-0 opacity-70 group-hover/work:opacity-100"
              aria-hidden
            />
            <span className="min-w-0 flex-1 truncate">
              {rollupLabel ??
                workSummary.lastActionLabel ??
                i18nT("{count, plural, one {# step} other {# steps}}", {
                  count: visibleStepCount,
                })}
            </span>
            <ActivityWorkBadges
              errorCount={workSummary.errorCount}
              attentionCount={workSummary.attentionCount}
            />
            {expanded ? (
              <IconChevronDown
                className="h-3 w-3 shrink-0 opacity-60 group-hover/work:opacity-100"
                aria-hidden
              />
            ) : (
              <IconChevronRight
                className="h-3 w-3 shrink-0 opacity-0 transition-opacity group-hover/work:opacity-70"
                aria-hidden
              />
            )}
          </>
        )}
      </button>
      {!expanded && latestNarration ? (
        <div className="mt-1 line-clamp-2 pl-7 pr-1 text-xs leading-relaxed text-muted-foreground">
          {latestNarration}
        </div>
      ) : null}
      {!expanded && renderEvidence.length > 0 ? (
        <CollapsedRenderEvidence pages={renderEvidence} />
      ) : null}
      {actionReceipts.map((receipt, index) => (
        <ActionReceiptCard
          key={`${receipt.title}-${index}`}
          receipt={receipt}
          projectId={projectId}
        />
      ))}
      {expanded ? (
        <div className="ml-2.5 mt-1 border-l border-border/60 pl-2.5">
          {openWhileWorking ? (
            // The page around it follows the newest step, so it must not scroll by itself.
            renderedBlocks
          ) : (
            <ActivityScrollRegion scrollToFirstAttention={hasAttention}>
              {renderedBlocks}
            </ActivityScrollRegion>
          )}
        </div>
      ) : null}
    </div>
  );
}

function CollapsedRenderEvidence({ pages }: { pages: string[] }) {
  const { t: i18nT } = useI18n();
  const visible = pages.slice(0, 4);
  const remaining = pages.length - visible.length;
  return (
    <div
      className="mt-1.5 flex max-w-full items-center gap-1.5 overflow-hidden pl-5"
      aria-label={i18nT("Rendered evidence checked by the agent")}
    >
      {visible.map((src, index) => (
        <img
          key={`${index}-${src.slice(0, 48)}`}
          src={src}
          alt={i18nT("Rendered evidence {value0}", { value0: index + 1 })}
          loading="lazy"
          className="h-12 w-16 shrink-0 rounded-sm border border-border bg-white object-cover object-top"
        />
      ))}
      {remaining > 0 ? (
        <span className="shrink-0 rounded-sm border border-border bg-background px-1.5 py-1 text-caption font-medium text-muted-foreground">
          +{remaining}
        </span>
      ) : null}
    </div>
  );
}

/**
 * Height-capped viewport for the expanded activity feed. Without the edge
 * fades, tool cards and dark code blocks get hard-sliced at the max-height
 * boundary and look like they continue underneath the chat text that follows
 * the group. The fades only appear on the edges that have more content to
 * scroll to, so short feeds render unchanged.
 *
 * With `scrollToFirstAttention`, the viewport opens scrolled to the first
 * failed step (falling back to the first needs-attention step) instead of the
 * top, so expanding a long run with an error lands the operator on it.
 */
function ActivityScrollRegion({
  children,
  scrollToFirstAttention = false,
}: {
  children: React.ReactNode;
  scrollToFirstAttention?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ top: false, bottom: false });

  // Mount-only: the region mounts on every expand, so each expand re-lands
  // on the first error. Scoped to this container's scrollTop — never the
  // page. The ref freezes the prop at mount so a mid-stream error appearing
  // later never yanks the scroll position out from under the operator.
  const scrollToAttentionOnMount = useRef(scrollToFirstAttention);
  useEffect(() => {
    if (!scrollToAttentionOnMount.current) return;
    const el = ref.current;
    if (!el) return;
    const target =
      el.querySelector<HTMLElement>('[data-activity-status="error"]') ??
      el.querySelector<HTMLElement>('[data-activity-status="attention"]');
    if (!target) return;
    el.scrollTop =
      target.getBoundingClientRect().top -
      el.getBoundingClientRect().top +
      el.scrollTop -
      8;
  }, []);

  const update = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const top = el.scrollTop > 4;
    const bottom = el.scrollTop + el.clientHeight < el.scrollHeight - 4;
    setEdges((prev) =>
      prev.top === top && prev.bottom === bottom ? prev : { top, bottom },
    );
  }, []);

  // Re-measure after every render: streamed tool results grow the content
  // without resizing the container, which ResizeObserver alone would miss.
  useEffect(() => {
    update();
  });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [update]);

  const maskImage =
    edges.top && edges.bottom
      ? "linear-gradient(to bottom, transparent, black 28px, black calc(100% - 28px), transparent)"
      : edges.bottom
        ? "linear-gradient(to bottom, black, black calc(100% - 28px), transparent)"
        : edges.top
          ? "linear-gradient(to bottom, transparent, black 28px, black)"
          : undefined;

  return (
    <div
      ref={ref}
      onScroll={update}
      className="max-h-[min(62vh,680px)] overflow-auto pr-1"
      style={maskImage ? { maskImage, WebkitMaskImage: maskImage } : undefined}
    >
      {children}
    </div>
  );
}

function InlineAgentWorkStatus({
  status,
  expanded,
  stepCount,
}: {
  status: AgentStatusSummary;
  expanded: boolean;
  stepCount: number;
}) {
  const { t: i18nT } = useI18n();
  const elapsed = useAgentStatusElapsed();
  const visibleStatus = describeAgentStatusAtElapsed(status, elapsed);

  return (
    <div className="min-w-0 space-y-1.5">
      <div className="text-xs text-muted-foreground tabular-nums">
        {i18nT("Working for {value0}", {
          value0: formatAgentStatusElapsed(elapsed),
        })}
      </div>
      <div className="flex min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground">
        <IconTerminal2 className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden />
        <span className="lodge-thinking-shimmer min-w-0 flex-1 truncate font-medium">
          {i18nT(visibleStatus.label)}
        </span>
        {stepCount > 0 ? (
          <span className="shrink-0 text-caption text-muted-foreground/75 tabular-nums">
            {i18nT("{count, plural, one {# step} other {# steps}}", {
              count: stepCount,
            })}
          </span>
        ) : null}
        {expanded ? (
          <IconChevronDown className="h-3 w-3 shrink-0 opacity-70" aria-hidden />
        ) : (
          <IconChevronRight
            className="h-3 w-3 shrink-0 opacity-0 transition-opacity group-hover/work:opacity-70"
            aria-hidden
          />
        )}
      </div>
    </div>
  );
}
