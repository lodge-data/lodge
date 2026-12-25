import { defineSourceText } from "@/lib/i18n";
import { useEffect, useRef } from "react";
import type { SetURLSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { getViewAs } from "@/api/viewAs";

export function useLibraryTabIntent({
  projectId,
  conversationId,
  urlConversationId,
  libraryRequested,
  hasPages,
  setSearchParams,
  refreshConversations,
}: {
  projectId: string | null;
  conversationId: string | null;
  urlConversationId: string | null;
  libraryRequested: boolean;
  hasPages: boolean;
  setSearchParams: SetURLSearchParams;
  refreshConversations: () => void | Promise<void>;
}) {
  const request = useRef<{
    projectId: string;
    promise: Promise<{ id: string }>;
  } | null>(null);
  useEffect(() => {
    if (!libraryRequested) {
      request.current = null;
      return;
    }
    // Viewing as someone saves no chat: the Library opens in the unsaved one.
    if (urlConversationId || !projectId || getViewAs()) return;
    // Commit the URL first. The normal conversation loader owns hydration;
    // changing its conversation state before the URL commits resets it again.
    if (request.current?.projectId !== projectId) {
      request.current = {
        projectId,
        promise: apiFetch<{ id: string }>("/research/conversations", {
          method: "POST",
          body: JSON.stringify({ project_id: projectId, title: null }),
        }),
      };
    }
    let cancelled = false;
    void request.current.promise
      .then((conversation) => {
        if (cancelled) return;
        setSearchParams(
          { conversation: conversation.id, library: "1" },
          { replace: true },
        );
        void refreshConversations();
      })
      .catch((error) => {
        if (!cancelled)
          toast.error(
            error instanceof Error
              ? error.message
              : defineSourceText("Could not open Library"),
          );
      });
    return () => {
      cancelled = true;
    };
  }, [
    libraryRequested,
    projectId,
    refreshConversations,
    setSearchParams,
    urlConversationId,
  ]);
  useEffect(() => {
    if (
      !libraryRequested ||
      !urlConversationId ||
      conversationId !== urlConversationId ||
      !hasPages
    )
      return;
    setSearchParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete("library");
        return next;
      },
      { replace: true },
    );
  }, [
    conversationId,
    hasPages,
    libraryRequested,
    setSearchParams,
    urlConversationId,
  ]);
}
