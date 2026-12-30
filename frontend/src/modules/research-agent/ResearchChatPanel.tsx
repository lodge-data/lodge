import { lazy, Suspense, useCallback, type RefObject } from "react";
import { Panel, type PanelImperativeHandle } from "react-resizable-panels";
import {
  ShellAlertTriangleIcon,
  ShellXIcon,
} from "@/components/layout/ShellIcons";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import type { ChatMessage } from "@/hooks/useResearchStream";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";
import { ChatTranscriptSkeleton } from "./ChatTranscriptSkeleton";
import { decideApproval } from "./approvalsApi";
import { DecisionInbox } from "@/modules/setup/DecisionInbox";
import { streamingAssistantIndex } from "./steeringPlacement";
import { EmptyStatePanel } from "./EmptyStatePanel";
import { ResearchComposer } from "./ResearchComposer";
import { WaitingChatLine } from "./WaitingChatLine";
import type { useResearchComposerController } from "./useResearchComposerController";
import { CHAT_OPEN_SIZE } from "./researchViewConstants";
import { defineSourceText, useI18n, type LocalizedText } from "@/lib/i18n";

type ComposerController = ReturnType<typeof useResearchComposerController>;

const MessageBubble = lazy(() =>
  import("./ChatMessageBubble").then((module) => ({
    default: module.MessageBubble,
  })),
);

interface ResearchChatPanelProps {
  panelRef: RefObject<PanelImperativeHandle | null>;
  centered: boolean;
  chatCollapsed: boolean;
  dragDepth: number;
  dragHandlers: ComposerController["dragHandlers"];
  scrollContainerRef: RefObject<HTMLDivElement | null>;
  chatControls: React.ReactNode;
  capabilityWarning: LocalizedText | null;
  onDismissCapabilityWarning?: () => void;
  loadingConversation: boolean;
  messages: ChatMessage[];
  messagesEndRef: RefObject<HTMLDivElement | null>;
  projectId: string | null;
  setChatCollapsed: (collapsed: boolean) => void;
  composer: ComposerController;
  pendingUrlConversationLoad: boolean;
  isStreaming: boolean;
  isStopping: boolean;
  waitingFor: string | null;
  conversationId: string | null;
  onExpand: (type: WorkspaceType, data: Record<string, unknown>) => void;
  onWorkspaceCommand: (command: Record<string, unknown>) => Promise<void>;
  onRetry: (messageId: string) => void;
  onEdit: (messageId: string, newText: string) => void;
  onStop: () => void;
}

export function ResearchChatPanel({
  panelRef,
  centered,
  chatCollapsed,
  dragDepth,
  dragHandlers,
  scrollContainerRef,
  chatControls,
  capabilityWarning,
  onDismissCapabilityWarning,
  loadingConversation,
  messages,
  messagesEndRef,
  projectId,
  setChatCollapsed,
  composer,
  pendingUrlConversationLoad,
  isStreaming,
  isStopping,
  waitingFor,
  conversationId,
  onExpand,
  onWorkspaceCommand,
  onRetry,
  onEdit,
  onStop,
}: ResearchChatPanelProps) {
  const { t: i18nT } = useI18n();
  const emptyChat = !loadingConversation && messages.length === 0;
  // A question the AI put on a card is answered here, where the person is.
  const asking = messages
    .findLast((message) => message.role === "assistant")
    ?.blocks.some((block) => block.type === "tool_start" && block.tool === "ask_user");
  const streamingIndex = streamingAssistantIndex(messages);
  const renderComposer = (placement: "dock" | "empty") => (
    <ResearchComposer
      centered={centered}
      placement={placement}
      projectId={projectId}
      input={composer.input}
      setInput={composer.setInput}
      isStreaming={isStreaming}
      isStopping={isStopping}
      pendingUrlConversationLoad={pendingUrlConversationLoad}
      uploadingBuildAsset={composer.uploadingBuildAsset}
      canAttachBuildContext={composer.canAttachBuildContext}
      canSubmitPrompt={composer.canSubmitPrompt}
      queuedPrompts={composer.queuedPrompts}
      setQueuedPrompts={composer.setQueuedPrompts}
      composerAttachments={composer.composerAttachments}
      uploadInputRef={composer.uploadInputRef}
      composerRef={composer.composerRef}
      showSlashCommands={composer.showSlashCommands}
      slashCommandMatches={composer.slashCommandMatches}
      selectedSlashCommandIndex={composer.selectedSlashCommandIndex}
      setSelectedSlashCommandIndex={composer.setSelectedSlashCommandIndex}
      fillSlashCommand={composer.fillSlashCommand}
      attachBuildContextFiles={composer.attachBuildContextFiles}
      removeComposerAttachment={composer.removeComposerAttachment}
      handleSubmit={composer.handleSubmit}
      handleKeyDown={composer.handleKeyDown}
      onStop={onStop}
    />
  );

  // Bound to the conversation rather than passed down from the stream
  // hook: the prompt belongs to the conversation, and a run that ended
  // between the prompt and the click should 404 rather than silently
  // apply to whatever is streaming now.
  const decideApprovalForRun = useCallback(
    async (
      requestId: string,
      decision: "approve_once" | "approve_session" | "deny",
    ) => {
      if (!conversationId) throw new Error(defineSourceText("No conversation for approval"));
      await decideApproval(conversationId, requestId, decision);
    },
    [conversationId],
  );

  return (
    <Panel
      id="chat"
      panelRef={panelRef}
      defaultSize={chatCollapsed ? "0%" : CHAT_OPEN_SIZE}
      minSize="16%"
      collapsible
      collapsedSize="0%"
      onResize={(size) => {
        const next = size.asPercentage === 0;
        setChatCollapsed(next);
      }}
    >
      <div
        inert={chatCollapsed}
        aria-hidden={chatCollapsed}
        className={`relative flex h-full min-h-0 min-w-0 flex-col overflow-hidden ${
          dragDepth > 0 ? "selection-drop" : ""
        }`}
        onDragEnter={dragHandlers.onDragEnter}
        onDragOver={dragHandlers.onDragOver}
        onDragLeave={dragHandlers.onDragLeave}
        onDrop={dragHandlers.onDrop}
      >
        {dragDepth > 0 && (
          <div className="pointer-events-none absolute inset-2 z-30 flex items-center justify-center rounded-lg border border-dashed border-selection-border-strong bg-background/80 text-sm font-medium text-foreground shadow-sm backdrop-blur-sm">
            {i18nT("Drop files to attach")}
          </div>
        )}
        <div className="shrink-0 border-b border-border/60 px-2 pt-2">
          {chatControls}
        </div>
        <div
          ref={scrollContainerRef}
          className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto px-2 py-2"
        >
          {capabilityWarning && (
            <div
              className={`mb-4 flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300 ${centered ? "mx-auto max-w-3xl" : ""}`}
            >
              <ShellAlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
              <span className="flex-1">{i18nT(capabilityWarning)}</span>
              {onDismissCapabilityWarning ? (
                <ShellTooltip label={defineSourceText("Dismiss warning")}>
                  <button
                    type="button"
                    onClick={onDismissCapabilityWarning}
                    className="-mr-1 rounded p-0.5 text-amber-700/75 hover:bg-amber-500/15 hover:text-amber-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-500/60 dark:text-amber-300/75 dark:hover:text-amber-200"
                    aria-label={i18nT("Dismiss warning")}
                  >
                    <ShellXIcon className="h-3.5 w-3.5" aria-hidden />
                  </button>
                </ShellTooltip>
              ) : null}
            </div>
          )}
          {loadingConversation ? (
            <ChatTranscriptSkeleton centered={centered} />
          ) : messages.length === 0 ? (
            <EmptyStatePanel composer={renderComposer("empty")} />
          ) : (
            <div
              className={`min-w-0 space-y-3 ${centered ? "mx-auto max-w-3xl" : ""}`}
            >
              <Suspense fallback={<MessageListLoading />}>
                {messages.map((message, index) => (
                  <div
                    key={message.id}
                    data-message-id={message.id}
                    className="min-w-0"
                  >
                    <MessageBubble
                      message={message}
                      projectId={projectId}
                      onExpand={onExpand}
                      onWorkspaceCommand={onWorkspaceCommand}
                      onRetry={onRetry}
                      onEdit={onEdit}
                      onStop={onStop}
                      onDecideApproval={decideApprovalForRun}
                      canAct={!isStreaming && !!conversationId}
                      isStreamingThis={isStreaming && index === streamingIndex}
                    />
                  </div>
                ))}
              </Suspense>
              {asking && conversationId && projectId ? (
                <DecisionInbox
                  key={conversationId}
                  projectId={projectId}
                  focusId={null}
                  seatsLeft={null}
                  conversationId={conversationId}
                  onChanged={() => undefined}
                />
              ) : null}
              <WaitingChatLine waitingFor={waitingFor} />
              <div ref={messagesEndRef} />
            </div>
          )}
        </div>
        {emptyChat ? null : renderComposer("dock")}
      </div>
    </Panel>
  );
}

/**
 * Fallback while the lazily-loaded message bubble chunk arrives. The parent
 * already applies the centred column, so this renders un-centred to avoid
 * nesting two reading columns.
 */
function MessageListLoading() {
  return <ChatTranscriptSkeleton />;
}
