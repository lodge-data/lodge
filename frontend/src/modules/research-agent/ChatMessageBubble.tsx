import { lazy, memo, Suspense, useState } from "react";
import type { CSSProperties, ElementType } from "react";
import {
  IconCheck,
  IconCopy,
  IconPencil,
  IconRefresh,
  IconSteeringWheel,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { MarkdownText } from "@/components/shared/MarkdownText";
import { ClaimCitationPills } from "@/modules/research-agent/ClaimCitationPills";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import type { ChatMessage, ContentBlock } from "@/hooks/useResearchStream";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";

import { ChatAttachmentCard } from "./ChatAttachmentCard";
import { DeliveredArtifactCard } from "./DeliveredArtifactCard";
import { deliveredArtifactsFromBlocks } from "./deliveredArtifacts";
import { getLiveAgentStatusFromBlocks } from "./ChatActivityModel";
import { extractAssistantText, extractUserText } from "./ChatMessageModel";
import { ErrorActionCard } from "./ErrorActionCard";
import { groupMessageBlocks } from "./groupMessageBlocks";
import { ApprovalPromptCard } from "./ApprovalPromptCard";
import type { ApprovalDecider } from "@/hooks/useResearchStream";
import { ArtifactPreviewCard } from "./preview/ArtifactPreviewCard";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";
import {
  AgentThinkingDisclosure,
  EmptyAgentWorkStatus,
} from "@/modules/agent-activity/AgentThinkingDisclosure";

const LazyToolGroup = lazy(() =>
  import("./ChatActivityGroup").then((module) => ({
    default: module.ToolGroup,
  })),
);
const WRAP_LONG_TEXT_STYLE = {
  overflowWrap: "anywhere",
  wordBreak: "break-word",
} satisfies CSSProperties;

/** Memoized: streaming delta flushes replace only the streaming message's
 *  object (useResearchStream's flush maps non-target messages through
 *  unchanged), so earlier bubbles skip re-rendering at delta cadence as
 *  long as the handler props passed down stay referentially stable. */
export const MessageBubble = memo(function MessageBubble({
  message,
  projectId,
  onExpand,
  onWorkspaceCommand,
  onRetry,
  onEdit,
  onStop,
  onDecideApproval,
  canAct,
  isStreamingThis,
  openWhileWorking,
}: {
  message: ChatMessage;
  projectId: string | null;
  onExpand?: (type: WorkspaceType, data: Record<string, unknown>) => void;
  onWorkspaceCommand?: (command: Record<string, unknown>) => void;
  onRetry?: (messageId: string) => void;
  onEdit?: (messageId: string, newText: string) => void;
  onStop?: () => void;
  onDecideApproval?: ApprovalDecider;
  canAct: boolean;
  isStreamingThis: boolean;
  /** Lists the steps while they happen instead of folding them. */
  openWhileWorking?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [editing, setEditing] = useState(false);
  const [editDraft, setEditDraft] = useState("");

  if (message.role === "user") {
    const text = extractUserText(message);
    if (editing) {
      const commit = () => {
        if (!editDraft.trim()) return;
        onEdit?.(message.id, editDraft);
        setEditing(false);
      };
      const cancel = () => {
        setEditing(false);
        setEditDraft("");
      };
      return (
        <div className="ph-no-capture flex min-w-0 justify-end">
          <div className="min-w-0 max-w-[80%] rounded-2xl bg-surface-selected p-2">
            <textarea
              autoFocus
              value={editDraft}
              onChange={(e) => setEditDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  commit();
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  cancel();
                }
              }}
              rows={Math.min(10, Math.max(2, editDraft.split("\n").length))}
              className="w-full resize-none rounded-md border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
            />
            <div className="mt-2 flex items-center justify-end gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={cancel}>
                {i18nT("Cancel")}
              </Button>
              <Button
                type="button"
                size="sm"
                onClick={commit}
                disabled={!editDraft.trim()}
              >
                {i18nT("Save & send")}
              </Button>
            </div>
          </div>
        </div>
      );
    }
    return (
      <div className="ph-no-capture group flex min-w-0 justify-end">
        <div className="flex min-w-0 max-w-[84%] flex-col items-end">
          {message.steering && (
            <div
              data-steering={message.steering}
              className="mb-1 flex items-center gap-1 pr-1 text-caption text-muted-foreground"
            >
              <IconSteeringWheel className="h-3 w-3" aria-hidden />
              {message.steering === "delivered"
                ? i18nT("Steering delivered to the running agent")
                : i18nT("Steering sent to the running agent")}
            </div>
          )}
          {message.attachments && message.attachments.length > 0 && (
            <div className="mb-1.5 flex max-w-full flex-wrap justify-end gap-1.5">
              {message.attachments.map((attachment) => (
                <ChatAttachmentCard
                  key={attachment.id}
                  attachment={attachment}
                  projectId={projectId}
                  compact
                />
              ))}
            </div>
          )}
          <div className="min-w-0 max-w-full rounded-2xl rounded-br-sm border border-border/50 bg-surface-active px-3.5 py-2 text-foreground">
            <UserMessageText text={text} />
          </div>
          <MessageActions
            canAct={canAct}
            copyText={text}
            onEdit={
              onEdit
                ? () => {
                    setEditDraft(text);
                    setEditing(true);
                  }
                : undefined
            }
            onRetry={onRetry ? () => onRetry(message.id) : undefined}
          />
        </div>
      </div>
    );
  }

  if (message.blocks.length === 0) {
    return <EmptyAgentWorkStatus />;
  }

  const { groups, toolInputByCallId, hasPendingToolStart } = groupMessageBlocks(
    message.blocks,
    isStreamingThis,
  );
  // Only rendered after the stream ends; skip the scan on per-token renders.
  const deliveredArtifacts = isStreamingThis
    ? []
    : deliveredArtifactsFromBlocks(message.blocks);
  if (groups.length === 0 && (!isStreamingThis || !hasPendingToolStart)) {
    return null;
  }
  const liveStatus = getLiveAgentStatusFromBlocks(
    message.blocks,
    isStreamingThis,
  );
  const lastWorkGroupIndex = groups.reduce(
    (last, group, index) => (group.kind === "work" ? index : last),
    -1,
  );
  const latestThinkingIndex = message.blocks.reduce(
    (latest, block, index) => (block.type === "thinking" ? index : latest),
    -1,
  );
  const latestVisibleBlockIndex = message.blocks.reduce(
    (latest, block, index) =>
      block.type === "phase" && block.phase === "thinking" ? latest : index,
    -1,
  );

  return (
    <div className="ph-no-capture group flex min-w-0 flex-col gap-2">
      {groups.map((group, gi) =>
        group.kind === "work" ? (
          <Suspense key={gi} fallback={<ToolGroupSkeleton />}>
            <LazyToolGroup
              blocks={group.blocks}
              toolInputByCallId={toolInputByCallId}
              liveStatus={gi === lastWorkGroupIndex ? liveStatus : null}
              onExpand={onExpand}
              onStop={onStop}
              onWorkspaceCommand={onWorkspaceCommand}
              projectId={projectId}
              openWhileWorking={openWhileWorking}
            />
          </Suspense>
        ) : (
          group.blocks.map(({ block, index }) => (
            <BlockRenderer
              key={index}
              block={block}
              projectId={projectId}
              canRetry={canAct}
              isActiveThinking={
                isStreamingThis &&
                index === latestThinkingIndex &&
                index === latestVisibleBlockIndex
              }
              hideActiveThinking={
                Boolean(liveStatus) && lastWorkGroupIndex >= 0
              }
              onRetry={onRetry ? () => onRetry(message.id) : undefined}
              onDecideApproval={onDecideApproval}
            />
          ))
        ),
      )}
      {!isStreamingThis && deliveredArtifacts.length > 0 && (
        <div className="flex min-w-0 flex-wrap gap-2">
          {deliveredArtifacts.map((artifact) =>
            projectId ? (
              <ArtifactPreviewCard
                key={artifact.assetId}
                artifact={artifact}
                projectId={projectId}
              />
            ) : (
              <DeliveredArtifactCard
                key={artifact.assetId}
                artifact={artifact}
                projectId={projectId}
              />
            ),
          )}
        </div>
      )}
      {!isStreamingThis && (
        <MessageActions
          canAct={canAct}
          copyText={extractAssistantText(message)}
          onRetry={onRetry ? () => onRetry(message.id) : undefined}
        />
      )}
    </div>
  );
});

function UserMessageText({ text }: { text: string }) {
  return (
    <div className="min-w-0 max-w-full">
      <p
        className="max-w-full whitespace-pre-wrap break-words text-sm [overflow-wrap:anywhere] [word-break:break-word]"
        style={WRAP_LONG_TEXT_STYLE}
      >
        {text}
      </p>
    </div>
  );
}

function ToolGroupSkeleton() {
  return (
    <div className="px-1.5 py-1" aria-hidden="true">
      <div className="flex items-center gap-2">
        <div className="h-3.5 w-3.5 shrink-0 animate-pulse rounded-sm bg-muted" />
        <div className="h-3 w-40 max-w-full animate-pulse rounded-sm bg-muted" />
      </div>
    </div>
  );
}

function MessageActions({
  canAct,
  copyText,
  onEdit,
  onRetry,
}: {
  canAct: boolean;
  copyText: string;
  onEdit?: () => void;
  onRetry?: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [copied, setCopied] = useState(false);

  if (!copyText && !onEdit && !onRetry) return null;

  const handleCopy = async () => {
    if (!copyText) return;
    try {
      await navigator.clipboard.writeText(copyText);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      toast.error(i18nT("Copy failed"));
    }
  };

  return (
    <div className="mt-1 flex items-center gap-0.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
      <MessageActionButton
        label={copied ? defineSourceText("Copied") : defineSourceText("Copy")}
        Icon={copied ? IconCheck : IconCopy}
        onClick={handleCopy}
        disabled={!copyText}
      />
      {onEdit && (
        <MessageActionButton
          label={defineSourceText("Edit")}
          Icon={IconPencil}
          onClick={onEdit}
          disabled={!canAct}
        />
      )}
      {onRetry && (
        <MessageActionButton
          label={defineSourceText("Retry")}
          Icon={IconRefresh}
          onClick={onRetry}
          disabled={!canAct}
        />
      )}
    </div>
  );
}

function MessageActionButton({
  label,
  Icon,
  onClick,
  disabled,
}: {
  label: string;
  Icon: ElementType;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <LightweightTooltip label={label}>
      <button
        type="button"
        onClick={onClick}
        disabled={disabled}
        aria-label={label}
        className="inline-flex h-6 w-6 items-center justify-center rounded-full text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground disabled:pointer-events-none disabled:opacity-40"
      >
        <Icon className="h-3.5 w-3.5" />
      </button>
    </LightweightTooltip>
  );
}

function BlockRenderer({
  block,
  projectId,
  canRetry,
  isActiveThinking,
  hideActiveThinking,
  onRetry,
  onDecideApproval,
}: {
  block: ContentBlock;
  projectId: string | null;
  canRetry: boolean;
  isActiveThinking: boolean;
  hideActiveThinking: boolean;
  onRetry?: () => void;
  onDecideApproval?: ApprovalDecider;
}) {
  switch (block.type) {
    case "text":
      if (!block.text.trim()) return null;
      return (
        <div
          className="prose prose-sm min-w-0 max-w-none break-words dark:prose-invert"
          style={WRAP_LONG_TEXT_STYLE}
        >
          <MarkdownText>{block.text}</MarkdownText>
          <ClaimCitationPills
            claims={block.claimCitations ?? []}
            allSources={block.allSources}
            projectId={projectId}
          />
        </div>
      );
    case "thinking":
      if (isActiveThinking && hideActiveThinking) return null;
      return (
        <AgentThinkingDisclosure
          content={block.text}
          active={isActiveThinking}
        />
      );
    case "approval":
      return (
        <ApprovalPromptCard
          requestId={block.requestId}
          tool={block.tool}
          summary={block.summary}
          details={block.details}
          reversible={block.reversible}
          decision={block.decision}
          onDecide={onDecideApproval ?? (async () => {})}
        />
      );
    case "goal_status":
      return <GoalStatusLine block={block} />;
    case "error":
      return (
        <ErrorActionCard
          message={block.message}
          detail={block.detail}
          kind={block.kind}
          autoRetry={block.autoRetry}
          canRetry={canRetry}
          onRetry={onRetry}
        />
      );
    case "tool_start":
      return null;
    case "tool_result":
      return null;
  }
}

function GoalStatusLine({
  block,
}: {
  block: Extract<ContentBlock, { type: "goal_status" }>;
}) {
  const { rich: i18nRich } = useI18n();
  const usage =
    block.tokenBudget === null
      ? `${block.tokensUsed.toLocaleString(getActiveLocale())} tokens`
      : `${block.tokensUsed.toLocaleString(getActiveLocale())} / ${block.tokenBudget.toLocaleString(getActiveLocale())} tokens`;
  return (
    <div className="min-w-0 border-l-2 border-primary/60 py-1 pl-2.5 text-xs">
      <div className="flex min-w-0 items-center gap-2">
        <span className="shrink-0 font-semibold text-foreground">
          {i18nRich("Goal {value0}", {
            value0: block.status.replaceAll("_", " "),
          })}
        </span>
        <span className="min-w-0 flex-1 truncate text-muted-foreground">
          {block.objective}
        </span>
      </div>
      <div className="mt-0.5 flex min-w-0 gap-2 text-caption text-muted-foreground">
        <span className="shrink-0">{usage}</span>
        {block.continuationCount > 0 ? (
          <span className="shrink-0">
            {i18nRich("continuation {value0}", {
              value0: block.continuationCount,
            })}
          </span>
        ) : null}
        {block.progress ? (
          <span className="min-w-0 truncate">{block.progress}</span>
        ) : null}
      </div>
    </div>
  );
}
