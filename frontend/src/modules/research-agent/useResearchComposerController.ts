import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  type RefObject,
  type SetStateAction,
} from "react";
import { toast } from "sonner";
import { getViewAs } from "@/api/viewAs";
import type { ChatAttachmentView } from "./ChatAttachmentCard";
import { materializeComposerAttachmentBatch } from "./composerAttachmentUpload";
import { submitPromptDuringRun } from "./composerSteering";
import {
  CHAT_SLASH_COMMANDS,
  fileToAttachment,
  revokeAttachmentPreview,
  type ComposerAttachment,
  type QueuedPrompt,
} from "./ResearchViewModel";
import {
  keepQueuedPrompts,
  onQueuedPromptKept,
  queuedPromptFromText,
  takeQueuedPrompts,
} from "./queuedPrompt";
import { joinDrafts, keepComposerDraft, takeComposerDraft } from "./composerDraft";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface ComposerControllerArgs {
  projectId: string | null;
  /** The chat this message box belongs to, from the moment it is asked for. */
  conversationId: string | null;
  pendingUrlConversationLoad: boolean;
  activeWorkflowAutomation: boolean;
  isStreaming: boolean;
  activeTabContext: (() => string | null) | null;
  ensureConversation: () => Promise<string>;
  refreshActiveWorkspace: (() => void) | undefined;
  startResearch: (
    question: string,
    projectId: string,
    conversationId: string,
    options: {
      displayText: string;
      attachments: ChatAttachmentView[];
      attachmentAssetIds: string[];
      queueForLater: () => void;
    },
  ) => void;
  clearConversationContext: () => Promise<void>;
  appendSteeringMessage: (text: string) => void;
}

function hasCursor(box: RefObject<HTMLElement | null>): boolean {
  return box.current !== null && document.activeElement === box.current;
}

export function useResearchComposerController({
  projectId,
  conversationId,
  pendingUrlConversationLoad,
  activeWorkflowAutomation,
  isStreaming,
  ensureConversation,
  refreshActiveWorkspace,
  startResearch,
  clearConversationContext,
  appendSteeringMessage,
}: ComposerControllerArgs) {
  const { t: i18nT } = useI18n();
  const [input, setInput] = useState("");
  const [selectedSlashCommandIndex, setSelectedSlashCommandIndex] = useState(0);
  const [queuedPrompts, setQueuedPrompts] = useState<QueuedPrompt[]>([]);
  const queuedPromptsRef = useRef<QueuedPrompt[]>([]);
  useEffect(() => {
    queuedPromptsRef.current = queuedPrompts;
  }, [queuedPrompts]);
  useEffect(() => () => keepQueuedPrompts(queuedPromptsRef.current), []);
  const [composerAttachments, setComposerAttachments] = useState<
    ComposerAttachment[]
  >([]);
  const composerAttachmentsRef = useRef<ComposerAttachment[]>([]);
  const [uploadingBuildAsset, setUploadingBuildAsset] = useState(false);
  const uploadingBuildAssetRef = useRef(false);
  const [agentPanelDragDepth, setAgentPanelDragDepth] = useState(0);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const uploadInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    composerAttachmentsRef.current = composerAttachments;
  }, [composerAttachments]);
  const inputRef = useRef("");
  useEffect(() => {
    inputRef.current = input;
  }, [input]);
  const draftChatRef = useRef(conversationId);
  useEffect(() => {
    draftChatRef.current = conversationId;
  }, [conversationId]);
  const onScreenRef = useRef(true);
  const submittingRef = useRef(false);
  // A layout effect, because the message box still has its cursor then.
  useLayoutEffect(() => {
    onScreenRef.current = true;
    return () => {
      onScreenRef.current = false;
      const attachments = composerAttachmentsRef.current;
      // A message on its way out is not a draft: sending carries on.
      if (submittingRef.current) return;
      if (draftChatRef.current === null) {
        attachments.forEach(revokeAttachmentPreview);
        return;
      }
      keepComposerDraft(draftChatRef.current, {
        text: inputRef.current,
        attachments,
        focused: hasCursor(composerRef),
      });
    };
  }, []);

  const restoredChatRef = useRef<string | null>(null);
  /** Puts back what this chat had waiting and unsent when it left the screen. */
  const restoreComposer = useCallback((restoredId: string) => {
    restoredChatRef.current = restoredId;
    const kept = takeQueuedPrompts(restoredId);
    if (kept.length > 0) setQueuedPrompts((prev) => [...kept, ...prev]);
    const draft = takeComposerDraft(restoredId);
    if (!draft) return;
    setInput((prev) => draft.text + prev);
    setComposerAttachments(
      (prev) =>
        joinDrafts(draft, { text: "", attachments: prev, focused: false }).attachments,
    );
    if (draft.focused) requestAnimationFrame(() => composerRef.current?.focus());
  }, []);
  useEffect(
    () =>
      onQueuedPromptKept((keptId) => {
        if (onScreenRef.current && restoredChatRef.current === keptId) restoreComposer(keptId);
      }),
    [restoreComposer],
  );

  const trimmedInput = input.trim();
  const slashCommandMatches = useMemo(
    () =>
      trimmedInput.startsWith("/")
        ? CHAT_SLASH_COMMANDS.filter((item) =>
            item.command.startsWith(trimmedInput),
          )
        : [],
    [trimmedInput],
  );
  const showSlashCommands =
    trimmedInput.startsWith("/") &&
    slashCommandMatches.length > 0 &&
    !pendingUrlConversationLoad;

  useEffect(() => {
    setSelectedSlashCommandIndex(0);
  }, [trimmedInput]);
  useEffect(() => {
    if (selectedSlashCommandIndex >= slashCommandMatches.length) {
      setSelectedSlashCommandIndex(Math.max(0, slashCommandMatches.length - 1));
    }
  }, [selectedSlashCommandIndex, slashCommandMatches.length]);

  const fillSlashCommand = useCallback((command: string) => {
    setInput(command);
    requestAnimationFrame(() => {
      const composer = composerRef.current;
      composer?.focus();
      composer?.setSelectionRange(command.length, command.length);
    });
  }, []);

  const buildQueuedPrompt = useCallback(
    (
      text: string,
      conversationIdForPrompt: string,
      attachments: ChatAttachmentView[] = [],
    ): QueuedPrompt =>
      queuedPromptFromText(
        text,
        conversationIdForPrompt,
        attachments,
      ),
    [],
  );

  const queuePrompt = useCallback(
    (prompt: QueuedPrompt) => {
      // The chat may have remounted while this message's file uploaded.
      if (onScreenRef.current) setQueuedPrompts((prev) => [...prev, prompt]);
      else keepQueuedPrompts([prompt]);
    },
    [],
  );

  const sendQueuedPrompt = useCallback(
    (prompt: QueuedPrompt) => {
      if (!projectId) return;
      startResearch(prompt.question, projectId, prompt.conversationId, {
        displayText: prompt.displayText,
        attachments: prompt.attachments,
        attachmentAssetIds: prompt.attachments
          .map((attachment) => attachment.asset?.id)
          .filter((id): id is string => Boolean(id)),
        queueForLater: () => queuePrompt(prompt),
      });
    },
    [projectId, queuePrompt, startResearch],
  );

  // Drain one queued prompt whenever the stream is idle. Depending on
  // ``queuedPrompts`` (not a ref) also covers the steer-fallback race:
  // a prompt queued just after the run ended still resubmits instead
  // of sitting until the next stream cycle.
  useEffect(() => {
    if (isStreaming || !projectId) return;
    const next = queuedPrompts[0];
    if (!next) return;
    setQueuedPrompts((prev) => prev.slice(1));
    sendQueuedPrompt(next);
  }, [isStreaming, projectId, queuedPrompts, sendQueuedPrompt]);

  const canAttachBuildContext =
    Boolean(projectId) && !pendingUrlConversationLoad && !uploadingBuildAsset;
  const canSubmitPrompt =
    (Boolean(input.trim()) || composerAttachments.length > 0) &&
    Boolean(projectId) &&
    !pendingUrlConversationLoad &&
    !uploadingBuildAsset;

  const attachBuildContextFiles = useCallback(
    (files: FileList | null) => {
      if (!files?.length || !projectId || !canAttachBuildContext) return;
      // Read now: clearing the picker below empties this same list, and React
      // may run the update later, as it does while a reply streams in.
      const added = Array.from(files).map(fileToAttachment);
      setComposerAttachments((prev) => [...prev, ...added]);
      if (uploadInputRef.current) uploadInputRef.current.value = "";
    },
    [canAttachBuildContext, projectId],
  );

  const removeComposerAttachment = useCallback(
    (attachment: ComposerAttachment) => {
      revokeAttachmentPreview(attachment);
      setComposerAttachments((prev) =>
        prev.filter((item) => item.id !== attachment.id),
      );
    },
    [],
  );

  const resetComposer = useCallback(() => {
    setInput("");
    setQueuedPrompts([]);
    composerAttachmentsRef.current.forEach(revokeAttachmentPreview);
    setComposerAttachments([]);
    if (uploadInputRef.current) uploadInputRef.current.value = "";
  }, []);

  const materializeComposerAttachments = useCallback(
    async (attachments: ComposerAttachment[], convId: string) => {
      if (attachments.length === 0) {
        return { attachments: [], failed: false };
      }
      if (!projectId) throw new Error(defineSourceText("No project selected"));
      uploadingBuildAssetRef.current = true;
      setUploadingBuildAsset(true);
      try {
        const result = await materializeComposerAttachmentBatch({
          attachments,
          projectId,
          conversationId: convId,
          updateAttachment: (attachmentId, patch) => {
            setComposerAttachments((prev) =>
              prev.map((item) =>
                item.id === attachmentId
                  ? { ...item, ...patch, id: item.id }
                  : item,
              ),
            );
          },
        });
        if (activeWorkflowAutomation && result.attachments.length > 0) {
          refreshActiveWorkspace?.();
        }
        if (result.failed) {
          toast.error(
            defineSourceText(
              "Some files could not be attached. Fix or remove them, then try again.",
            ),
          );
        }
        return result;
      } finally {
        uploadingBuildAssetRef.current = false;
        setUploadingBuildAsset(false);
        if (uploadInputRef.current) uploadInputRef.current.value = "";
      }
    },
    [activeWorkflowAutomation, projectId, refreshActiveWorkspace],
  );

  const handleSubmit = useCallback(
    async (event: FormEvent) => {
      event.preventDefault();
      const question = trimmedInput || "Use the attached file.";
      if (
        !question ||
        !projectId ||
        pendingUrlConversationLoad ||
        uploadingBuildAssetRef.current
      ) {
        return;
      }
      if (question === "/clear") {
        resetComposer();
        await clearConversationContext();
        return;
      }
      const viewing = getViewAs();
      if (viewing) {
        toast.error(
          i18nT("You are viewing as {label}, so you cannot change anything.", {
            label: viewing.label,
          }),
        );
        return;
      }
      const localAttachments = [...composerAttachments];
      let targetConversationId: string;
      let sentAttachments: ChatAttachmentView[];
      /** Unsent after all: the message box, if it is back, gets it again. */
      const keepUnsent = () => {
        if (onScreenRef.current || draftChatRef.current === null) return;
        keepComposerDraft(draftChatRef.current, {
          text: input,
          attachments: localAttachments,
          focused: false,
        });
      };
      submittingRef.current = true;
      try {
        targetConversationId = await ensureConversation();
        const materialization = await materializeComposerAttachments(
          localAttachments,
          targetConversationId,
        );
        if (materialization.failed) {
          keepUnsent();
          return;
        }
        sentAttachments = materialization.attachments;
      } catch (err) {
        const message =
          err instanceof Error
            ? err.message
            : defineSourceText("File upload failed");
        toast.error(message);
        keepUnsent();
        return;
      } finally {
        submittingRef.current = false;
      }
      localAttachments.forEach(revokeAttachmentPreview);
      setComposerAttachments((prev) =>
        prev.filter(
          (attachment) =>
            !localAttachments.some((sent) => sent.id === attachment.id),
        ),
      );
      const prompt = buildQueuedPrompt(
        question,
        targetConversationId,
        sentAttachments,
      );
      setInput("");
      if (isStreaming) {
        // Mid-run: steer the live agent instead of queueing until the
        // run ends. Falls back to the local queue when steering is not
        // possible (attachments present, run just ended, endpoint
        // failure); the drain effect above resubmits it normally.
        await submitPromptDuringRun({
          conversationId: targetConversationId,
          text: question,
          textOnly: sentAttachments.length === 0,
          onSteered: appendSteeringMessage,
          enqueueLocally: () => queuePrompt(prompt),
        });
        return;
      }
      sendQueuedPrompt(prompt);
    },
    [
      appendSteeringMessage,
      buildQueuedPrompt,
      clearConversationContext,
      composerAttachments,
      ensureConversation,
      i18nT,
      input,
      isStreaming,
      materializeComposerAttachments,
      pendingUrlConversationLoad,
      projectId,
      queuePrompt,
      resetComposer,
      sendQueuedPrompt,
      trimmedInput,
    ],
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLTextAreaElement>) => {
      if (showSlashCommands) {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          setSelectedSlashCommandIndex((idx) =>
            Math.min(idx + 1, slashCommandMatches.length - 1),
          );
          return;
        }
        if (event.key === "ArrowUp") {
          event.preventDefault();
          setSelectedSlashCommandIndex((idx) => Math.max(idx - 1, 0));
          return;
        }
        if (event.key === "Escape") {
          event.preventDefault();
          setInput("");
          return;
        }
        if (event.key === "Tab" || event.key === "Enter") {
          const selected =
            slashCommandMatches[selectedSlashCommandIndex] ??
            slashCommandMatches[0];
          if (!selected) return;
          event.preventDefault();
          if (
            event.key === "Enter" &&
            trimmedInput === selected.command &&
            selected.command === "/clear"
          ) {
            setInput("");
            void clearConversationContext();
            return;
          }
          fillSlashCommand(selected.command);
          return;
        }
      }
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        void handleSubmit(event);
      }
    },
    [
      clearConversationContext,
      fillSlashCommand,
      handleSubmit,
      selectedSlashCommandIndex,
      showSlashCommands,
      slashCommandMatches,
      trimmedInput,
    ],
  );

  return {
    input,
    setInput,
    selectedSlashCommandIndex,
    setSelectedSlashCommandIndex,
    queuedPrompts,
    setQueuedPrompts,
    restoreComposer,
    queuePrompt,
    composerAttachments,
    uploadingBuildAsset,
    agentPanelDragDepth,
    composerRef,
    uploadInputRef,
    trimmedInput,
    slashCommandMatches,
    showSlashCommands,
    canAttachBuildContext,
    canSubmitPrompt,
    fillSlashCommand,
    attachBuildContextFiles,
    removeComposerAttachment,
    handleSubmit,
    handleKeyDown,
    dragHandlers: createDragHandlers(
      canAttachBuildContext,
      attachBuildContextFiles,
      setAgentPanelDragDepth,
    ),
    resetComposer,
  };
}

function createDragHandlers(
  canAttachBuildContext: boolean,
  attachBuildContextFiles: (files: FileList | null) => void,
  setAgentPanelDragDepth: Dispatch<SetStateAction<number>>,
) {
  const hasDraggedFiles = (event: DragEvent<HTMLElement>) =>
    Array.from(event.dataTransfer.types).includes("Files");
  return {
    onDragEnter(event: DragEvent<HTMLDivElement>) {
      if (!hasDraggedFiles(event)) return;
      event.preventDefault();
      event.stopPropagation();
      setAgentPanelDragDepth((depth) => depth + 1);
      event.dataTransfer.dropEffect = canAttachBuildContext ? "copy" : "none";
    },
    onDragOver(event: DragEvent<HTMLDivElement>) {
      if (!hasDraggedFiles(event)) return;
      event.preventDefault();
      event.stopPropagation();
      event.dataTransfer.dropEffect = canAttachBuildContext ? "copy" : "none";
    },
    onDragLeave(event: DragEvent<HTMLDivElement>) {
      if (!hasDraggedFiles(event)) return;
      event.preventDefault();
      event.stopPropagation();
      setAgentPanelDragDepth((depth) => Math.max(0, depth - 1));
    },
    onDrop(event: DragEvent<HTMLDivElement>) {
      if (!hasDraggedFiles(event)) return;
      event.preventDefault();
      event.stopPropagation();
      setAgentPanelDragDepth(0);
      attachBuildContextFiles(event.dataTransfer.files);
    },
  };
}
