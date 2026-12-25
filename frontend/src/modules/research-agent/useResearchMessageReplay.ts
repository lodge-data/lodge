import { useCallback, useRef } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import type { ChatMessage, useResearchStream } from "@/hooks/useResearchStream";
import { useLatest } from "@/hooks/useLatest";
import { useI18n } from "@/lib/i18n";
import { queuedPromptFromText } from "./queuedPrompt";
import type { QueuedPrompt } from "./ResearchViewModel";
import { disarmAutoRetry, extractUserText } from "./ChatMessageModel";

interface ResearchMessageReplayArgs {
  messages: ChatMessage[];
  conversationId: string | null;
  projectId: string | null | undefined;
  isStreaming: boolean;
  setMessages: ReturnType<typeof useResearchStream>["setMessages"];
  startResearch: ReturnType<typeof useResearchStream>["startResearch"];
  setComposerInput: (value: string) => void;
  queuePrompt: (prompt: QueuedPrompt) => void;
}

export function useResearchMessageReplay({
  messages,
  conversationId,
  projectId,
  isStreaming,
  setMessages,
  startResearch,
  setComposerInput,
  queuePrompt,
}: ResearchMessageReplayArgs) {
  const { t: i18nT } = useI18n();
  const messagesRef = useLatest(messages);
  const replayFromUserMessage = useCallback(
    async (anchorId: string, text: string) => {
      // The server never stored an unsent question, so there is nothing to
      // rewind, and the conversation itself may not exist yet.
      const unsent =
        messagesRef.current.find((message) => message.id === anchorId)?.unsent === true;
      const rewindConversation = unsent ? null : conversationId;
      if (!projectId || isStreaming || (!unsent && !conversationId)) return;
      const trimmed = text.trim();
      if (!trimmed) return;
      let restoreSnapshot: ChatMessage[] | null = null;
      setMessages((previous) => {
        const index = previous.findIndex((message) => message.id === anchorId);
        if (index === -1) return previous;
        restoreSnapshot = previous;
        return previous.slice(0, index);
      });
      if (rewindConversation) {
        try {
          await apiFetch(
            `/research/conversations/${rewindConversation}/messages/${anchorId}/truncate`,
            { method: "POST" },
          );
        } catch (error) {
          if (restoreSnapshot) setMessages(disarmAutoRetry(restoreSnapshot));
          toast.error(
            error instanceof Error
              ? error.message
              : i18nT("Failed to rewind conversation"),
          );
          return;
        }
      }
      startResearch(trimmed, projectId, conversationId ?? undefined, {
        displayText: trimmed,
        queueForLater: () => {
          if (conversationId) queuePrompt(queuedPromptFromText(trimmed, conversationId));
        },
      });
    },
    [conversationId, i18nT, isStreaming, messagesRef, projectId, queuePrompt, setMessages, startResearch],
  );

  const retryPending = useRef(false);
  const handleRetryMessage = useCallback(
    async (messageId: string) => {
      if (!projectId || isStreaming || retryPending.current) return;
      const thread = messagesRef.current;
      const index = thread.findIndex((message) => message.id === messageId);
      if (index === -1) return;
      const target = thread[index];
      // An answer to an unsent question has no saved checkpoint to resume,
      // so retrying it resends the question below.
      const answersUnsent = thread[index - 1]?.unsent === true;
      if (
        conversationId &&
        !answersUnsent &&
        target.role === "assistant" &&
        target.blocks.some((block) => block.type === "error")
      ) {
        retryPending.current = true;
        setMessages(disarmAutoRetry);
        try {
          await startResearch("", projectId, conversationId, {
            suppressUserMessage: true,
            resumeCheckpoint: true,
          });
        } finally {
          retryPending.current = false;
        }
        return;
      }
      if (target.role === "user") {
        replayFromUserMessage(target.id, extractUserText(target));
        return;
      }
      for (let previous = index - 1; previous >= 0; previous -= 1) {
        const message = thread[previous];
        if (message.role === "user") {
          replayFromUserMessage(message.id, extractUserText(message));
          return;
        }
      }
    },
    [conversationId, isStreaming, messagesRef, projectId, replayFromUserMessage, setMessages, startResearch],
  );

  const handleEditMessage = useCallback(
    (messageId: string, newText: string) => {
      const trimmed = newText.trim();
      if (!trimmed) return;
      setComposerInput(trimmed);
      replayFromUserMessage(messageId, trimmed);
    },
    [replayFromUserMessage, setComposerInput],
  );

  return { handleEditMessage, handleRetryMessage };
}
