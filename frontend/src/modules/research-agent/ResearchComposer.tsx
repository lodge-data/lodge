import type {
  ChangeEvent,
  Dispatch,
  FormEvent,
  KeyboardEvent,
  RefObject,
  SetStateAction,
} from "react";
import { useComposerHeight } from "./useComposerHeight";
import {
  ShellPaperclipIcon,
  ShellPlayerStopIcon,
  ShellSendIcon,
  ShellXIcon,
} from "@/components/layout/ShellIcons";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { ComposerControls } from "./ComposerControls";
import { useAgentRunSettings } from "./useAgentRunSettings";
import { ChatAttachmentCard } from "./ChatAttachmentCard";
import type { ComposerAttachment, QueuedPrompt } from "./ResearchViewModel";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

type SlashCommand = {
  command: string;
  label: LocalizedText;
  description: LocalizedText;
};

interface ResearchComposerProps {
  centered: boolean;
  placement?: "dock" | "empty";
  projectId: string | null;
  input: string;
  setInput: (value: string) => void;
  isStreaming: boolean;
  isStopping: boolean;
  pendingUrlConversationLoad: boolean;
  uploadingBuildAsset: boolean;
  canAttachBuildContext: boolean;
  canSubmitPrompt: boolean;
  queuedPrompts: QueuedPrompt[];
  setQueuedPrompts: Dispatch<SetStateAction<QueuedPrompt[]>>;
  composerAttachments: ComposerAttachment[];
  uploadInputRef: RefObject<HTMLInputElement | null>;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  showSlashCommands: boolean;
  slashCommandMatches: readonly SlashCommand[];
  selectedSlashCommandIndex: number;
  setSelectedSlashCommandIndex: (index: number) => void;
  fillSlashCommand: (command: string) => void;
  attachBuildContextFiles: (files: FileList | null) => void;
  removeComposerAttachment: (attachment: ComposerAttachment) => void;
  handleSubmit: (event: FormEvent) => void;
  handleKeyDown: (event: KeyboardEvent<HTMLTextAreaElement>) => void;
  onStop: () => void;
}

export function ResearchComposer({
  centered,
  placement = "dock",
  projectId,
  input,
  setInput,
  isStreaming,
  isStopping,
  pendingUrlConversationLoad,
  uploadingBuildAsset,
  canAttachBuildContext,
  canSubmitPrompt,
  queuedPrompts,
  setQueuedPrompts,
  composerAttachments,
  uploadInputRef,
  composerRef,
  showSlashCommands,
  slashCommandMatches,
  selectedSlashCommandIndex,
  setSelectedSlashCommandIndex,
  fillSlashCommand,
  attachBuildContextFiles,
  removeComposerAttachment,
  handleSubmit,
  handleKeyDown,
  onStop,
}: ResearchComposerProps) {
  const { t: i18nT } = useI18n();
  const runSettings = useAgentRunSettings();
  const frameClass =
    placement === "empty"
      ? "mx-auto w-full max-w-2xl"
      : centered
        ? "mx-auto max-w-3xl"
        : "";
  useComposerHeight(composerRef, input);
  return (
    <div
      className={
        placement === "empty"
          ? "w-full bg-transparent px-2 py-0"
          : "bg-background px-2.5 pb-2.5 pt-1.5"
      }
    >
      {queuedPrompts.length > 0 && (
        <div className={`mb-2 flex flex-col gap-1.5 ${frameClass}`}>
          {queuedPrompts.map((prompt, index) => (
            <QueuedPromptRow
              key={prompt.id}
              prompt={prompt}
              index={index}
              onRemove={() =>
                setQueuedPrompts((prev) =>
                  prev.filter((item) => item.id !== prompt.id),
                )
              }
            />
          ))}
        </div>
      )}
      <div className={frameClass}>
        <form
          onSubmit={handleSubmit}
          className="relative min-w-0 rounded-2xl border border-border/80 bg-background transition-colors duration-150 focus-within:border-ring/70"
        >
          {showSlashCommands && (
            <SlashCommandMenu
              matches={slashCommandMatches}
              selectedIndex={selectedSlashCommandIndex}
              onSelectIndex={setSelectedSlashCommandIndex}
              onFill={fillSlashCommand}
            />
          )}
          <input
            ref={uploadInputRef}
            type="file"
            multiple
            accept=".pdf,.doc,.docx,.txt,.html,.csv,.tsv,.xls,.xlsx,.xlsm,application/pdf,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/html,text/csv,text/tab-separated-values,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel.sheet.macroenabled.12"
            className="hidden"
            onChange={(event: ChangeEvent<HTMLInputElement>) => {
              attachBuildContextFiles(event.target.files);
            }}
          />
          {composerAttachments.length > 0 && (
            <div className="flex flex-wrap gap-1.5 px-3 pt-2.5 pb-0.5">
              {composerAttachments.map((attachment) => (
                <ChatAttachmentCard
                  key={attachment.id}
                  attachment={attachment}
                  projectId={projectId}
                  compact
                  onRemove={() => removeComposerAttachment(attachment)}
                />
              ))}
            </div>
          )}
          <textarea
            ref={composerRef}
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={handleKeyDown}
            aria-label={i18nT("Message your AI")}
            data-tour="agent-composer"
            placeholder={composerPlaceholder({
              projectId,
              pendingUrlConversationLoad,
              uploadingBuildAsset,
              isStreaming,
            })}
            disabled={
              !projectId || pendingUrlConversationLoad || uploadingBuildAsset
            }
            rows={1}
            className="scrollbar-none block min-h-[38px] max-h-[min(160px,25dvh)] w-full min-w-0 resize-none overflow-y-auto bg-transparent px-3.5 pb-1 pt-2.5 text-sm leading-5 placeholder:text-muted-foreground focus:outline-none disabled:opacity-60"
          />
          <ComposerControls
            permissionMode={runSettings.permissionMode}
            onPermissionModeChange={runSettings.setPermissionMode}
            models={runSettings.models}
            modelId={runSettings.modelId}
            modelLabel={runSettings.modelLabel}
            onModelChange={runSettings.setModelId}
            onModelPickerOpen={runSettings.refreshModels}
            disabled={!projectId || isStreaming}
            leading={
              <LightweightTooltip label={defineSourceText("Attach file")}>
                <button
                  type="button"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
                  disabled={!canAttachBuildContext}
                  aria-label={i18nT("Attach file")}
                  onClick={() => uploadInputRef.current?.click()}
                >
                  <ShellPaperclipIcon className="h-4 w-4" aria-hidden />
                </button>
              </LightweightTooltip>
            }
            trailing={
              <div className="flex shrink-0 items-center gap-1.5">
                {(!isStreaming ||
                  input.trim().length > 0 ||
                  composerAttachments.length > 0) && (
                  <LightweightTooltip
                    label={
                      isStreaming
                        ? defineSourceText("Send guidance")
                        : defineSourceText("Send")
                    }
                  >
                    <Button
                      type="submit"
                      size="icon"
                      className="h-7 w-7 rounded-full"
                      disabled={!canSubmitPrompt}
                      aria-label={
                        isStreaming ? i18nT("Send guidance") : i18nT("Send")
                      }
                    >
                      <ShellSendIcon className="h-3.5 w-3.5" aria-hidden />
                    </Button>
                  </LightweightTooltip>
                )}
                {isStreaming && (
                  <LightweightTooltip
                    label={
                      isStopping
                        ? defineSourceText("Stopping")
                        : defineSourceText("Stop agent")
                    }
                  >
                    <Button
                      type="button"
                      size="icon"
                      variant="destructive"
                      className="h-7 w-7 rounded-full"
                      onClick={onStop}
                      disabled={isStopping}
                      aria-label={i18nT("Stop agent")}
                    >
                      <ShellPlayerStopIcon className="h-3.5 w-3.5" aria-hidden />
                    </Button>
                  </LightweightTooltip>
                )}
              </div>
            }
          />
        </form>
      </div>
    </div>
  );
}

function QueuedPromptRow({
  prompt,
  index,
  onRemove,
}: {
  prompt: QueuedPrompt;
  index: number;
  onRemove: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="flex items-center gap-2 rounded-full bg-surface-raised py-1 pl-3 pr-1 text-xs">
      {i18nRich("<tag0> Queued {value0} </tag0> <tag1> {value1} </tag1>", {
        value0: index + 1,
        tag0: (chunks) => (
          <span className="shrink-0 font-medium text-muted-foreground">
            {chunks}
          </span>
        ),
        value1: prompt.displayText,
        tag1: (chunks) => (
          <span className="min-w-0 flex-1 truncate text-foreground/80">
            {chunks}
          </span>
        ),
      })}
      <button
        type="button"
        onClick={onRemove}
        className="rounded-full p-1 text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground"
        aria-label={i18nT("Remove queued message")}
      >
        <ShellXIcon className="h-3.5 w-3.5" aria-hidden />
      </button>
    </div>
  );
}

function SlashCommandMenu({
  matches,
  selectedIndex,
  onSelectIndex,
  onFill,
}: {
  matches: readonly SlashCommand[];
  selectedIndex: number;
  onSelectIndex: (index: number) => void;
  onFill: (command: string) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="absolute bottom-full left-0 z-20 mb-2 w-full max-w-sm rounded-xl border border-border/60 bg-popover p-1.5 shadow-lg">
      {matches.map((item, index) => (
        <button
          key={item.command}
          type="button"
          onMouseEnter={() => onSelectIndex(index)}
          onClick={() => onFill(item.command)}
          className={`flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left focus:outline-none ${
            matches[selectedIndex]?.command === item.command
              ? "bg-surface-hover text-foreground"
              : "hover:bg-surface-hover"
          }`}
        >
          <span className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 font-mono text-xs text-foreground">
            {item.command}
          </span>
          <span className="min-w-0">
            <span className="block text-sm font-medium">
              {i18nT(item.label)}
            </span>
            <span className="block truncate text-xs text-muted-foreground">
              {i18nT(item.description)}
            </span>
          </span>
        </button>
      ))}
    </div>
  );
}

function composerPlaceholder({
  projectId,
  pendingUrlConversationLoad,
  uploadingBuildAsset,
  isStreaming,
}: {
  projectId: string | null;
  pendingUrlConversationLoad: boolean;
  uploadingBuildAsset: boolean;
  isStreaming: boolean;
}) {
  if (!projectId) return "Loading project...";
  if (pendingUrlConversationLoad) return "Loading conversation...";
  if (uploadingBuildAsset) return "Attaching file...";
  if (isStreaming) return "Message the running agent...";
  return "Ask anything...";
}
