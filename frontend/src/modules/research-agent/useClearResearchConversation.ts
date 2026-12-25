import { useCallback } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { useI18n } from "@/lib/i18n";

interface ClearResearchConversationArgs {
  conversationId: string | null;
  isStreaming: boolean;
  stopResearch: () => Promise<unknown>;
  clearMessages: () => void;
  setConversationId: (conversationId: string | null) => void;
  refreshConversations: () => Promise<unknown> | void;
}

export function useClearResearchConversation({
  conversationId,
  isStreaming,
  stopResearch,
  clearMessages,
  setConversationId,
  refreshConversations,
}: ClearResearchConversationArgs) {
  const { t: i18nT } = useI18n();
  return useCallback(async () => {
    try {
      if (isStreaming) await stopResearch();
      if (!conversationId) {
        clearMessages();
        toast.success(i18nT("Chat context cleared"));
        return;
      }
      await apiFetch(`/research/conversations/${conversationId}/clear`, {
        method: "POST",
      });
      clearMessages();
      setConversationId(conversationId);
      void refreshConversations();
      toast.success(i18nT("Chat context cleared"));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Failed to clear chat"),
      );
    }
  }, [
    clearMessages,
    conversationId,
    i18nT,
    isStreaming,
    refreshConversations,
    setConversationId,
    stopResearch,
  ]);
}
