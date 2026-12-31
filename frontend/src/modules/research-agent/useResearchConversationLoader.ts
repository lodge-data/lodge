import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type RefObject,
  type SetStateAction,
} from "react";
import type { ChatMessage, useResearchStream } from "@/hooks/useResearchStream";
import type {
  WorkspaceKind,
  WorkspaceTabsServerState,
} from "@/hooks/useWorkspaceTabs";
import type { SetURLSearchParams } from "react-router-dom";
import { apiFetch } from "@/api/client";
import { ApiRequestError } from "@/api/response";
import { changeTabs } from "@/hooks/workspaceTabTransport";
import { findLatestTabToolCallId } from "./tabToolGuards";
import {
  chatMessagesFromApiMessages,
  type APIMessage,
} from "./ResearchViewModel";

interface ConversationSummaryLike {
  id: string;
}

interface ConversationLoaderArgs {
  projectId: string | null;
  conversationId: string | null;
  urlConversationId: string | null;
  urlWorkspaceKind?: WorkspaceKind | null;
  urlWorkspaceId?: string | null;
  isStreaming: boolean;
  conversations: ConversationSummaryLike[];
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>;
  clearMessages: () => void;
  setConversationId: (id: string | null) => void;
  refreshConversations: () => void | Promise<void>;
  setSearchParams: SetURLSearchParams;
  resetForConversationSwitch: () => void;
  hydrateFromServer: (state: WorkspaceTabsServerState) => void;
  lastAppliedToolCallIdRef: RefObject<string | null>;
  setConversationLoadErrorId: Dispatch<SetStateAction<string | null>>;
  resetComposer: () => void;
  clearQueuedPrompts: () => void;
  /** Puts back messages that were waiting when this chat was last on screen. */
  restoreQueuedPrompts: (conversationId: string) => void;
  startResearch: ReturnType<typeof useResearchStream>["startResearch"];
  /** Tail a run that survived a reload; no-op when none is active. */
  reattachToRun: (
    conversationId: string,
    onAttached?: () => void,
  ) => Promise<boolean>;
}

export function useResearchConversationLoader({
  projectId,
  conversationId,
  urlConversationId,
  urlWorkspaceKind,
  urlWorkspaceId,
  isStreaming,
  setMessages,
  clearMessages,
  setConversationId,
  refreshConversations,
  setSearchParams,
  resetForConversationSwitch,
  hydrateFromServer,
  lastAppliedToolCallIdRef,
  setConversationLoadErrorId,
  resetComposer,
  clearQueuedPrompts,
  restoreQueuedPrompts,
  reattachToRun,
  startResearch,
}: ConversationLoaderArgs) {
  const [loadingConversation, setLoadingConversation] = useState(false);
  const autoLoadedRef = useRef<Set<string>>(new Set());
  const loadingConvRef = useRef<string | null>(null);
  const lastProjectIdRef = useRef<string | null>(null);
  const prevStreaming = useRef(false);
  const activeRoute = useRef(urlConversationId);
  useEffect(() => {
    activeRoute.current = urlConversationId;
    return () => {
      activeRoute.current = null;
    };
  }, [urlConversationId]);

  const loadConversation = useCallback(
    async (convId: string) => {
      if (loadingConvRef.current === convId) return;
      loadingConvRef.current = convId;
      setConversationLoadErrorId(null);
      clearQueuedPrompts();
      lastAppliedToolCallIdRef.current = null;
      resetForConversationSwitch();
      setLoadingConversation(true);
      try {
        const [msgs, workspace] = await Promise.all([
          apiFetch<APIMessage[]>(`/research/conversations/${convId}`),
          loadConversationWorkspace({
            convId,
            loadingConvRef,
            workspaceKind: urlWorkspaceKind,
            workspaceId: urlWorkspaceId,
          }),
        ]);
        if (loadingConvRef.current !== convId) return;
        if (workspace) hydrateFromServer(workspace);
        const chatMsgs = chatMessagesFromApiMessages(msgs);
        lastAppliedToolCallIdRef.current = findLatestTabToolCallId(chatMsgs);
        setMessages(chatMsgs);
        setConversationId(convId);
        // If a run is still in flight (e.g. the operator reloaded
        // mid-turn), tail it live; otherwise the persisted transcript
        // we just rendered is the whole story.
        if (
          loadingConvRef.current === null ||
          loadingConvRef.current === convId
        ) {
          if (
            projectId &&
            msgs.length === 1 &&
            msgs[0].role === "user" &&
            msgs[0].metadata_json?.signup_prompt
          ) {
            // The first turn is already persisted. Resume it without appending
            // another user message, or follow a run started in another tab.
            void reattachToRun(convId).then((attached) => {
              if (
                !attached &&
                lastProjectIdRef.current === projectId &&
                !loadingConvRef.current &&
                activeRoute.current === convId
              ) {
                void startResearch("", projectId, convId, {
                  suppressUserMessage: true,
                  resumeCheckpoint: true,
                });
              }
            });
          } else {
            // With a run going they wait for it; without one they are sent.
            const restore = () => restoreQueuedPrompts(convId);
            void reattachToRun(convId, restore).then((attached) => {
              if (!attached && activeRoute.current === convId) restore();
            });
          }
        }
      } catch (err) {
        if (loadingConvRef.current !== convId) return;
        autoLoadedRef.current.add(convId);
        clearMessages();
        setConversationId(null);
        resetComposer();
        if (conversationIsGone(err)) {
          // A deleted chat, or one this person cannot open, is not worth an
          // error: drop it from the link and the project entry resumes the
          // latest chat, keeping any page or workspace the link asked for.
          // The load stays pending (no error recorded), so the view keeps its
          // loading shell instead of painting a fallback for one frame.
          setSearchParams(
            (previous) => {
              const next = new URLSearchParams(previous);
              if (next.get("conversation") === convId)
                next.delete("conversation");
              return next;
            },
            { replace: true },
          );
          return;
        }
        setConversationLoadErrorId(convId);
        console.warn("Failed to load conversation", err);
      } finally {
        if (loadingConvRef.current === convId) {
          setLoadingConversation(false);
          loadingConvRef.current = null;
        }
      }
    },
    [
      clearQueuedPrompts,
      clearMessages,
      hydrateFromServer,
      lastAppliedToolCallIdRef,
      reattachToRun,
      restoreQueuedPrompts,
      projectId,
      startResearch,
      resetComposer,
      resetForConversationSwitch,
      setConversationId,
      setConversationLoadErrorId,
      setMessages,
      setSearchParams,
      urlWorkspaceKind,
      urlWorkspaceId,
    ],
  );

  useEffect(() => {
    if (!urlConversationId) return;
    if (isStreaming) return;
    if (conversationId === urlConversationId) return;
    if (autoLoadedRef.current.has(urlConversationId)) return;
    autoLoadedRef.current.add(urlConversationId);
    void loadConversation(urlConversationId);
  }, [urlConversationId, conversationId, isStreaming, loadConversation]);

  useEffect(() => {
    if (lastProjectIdRef.current === projectId) return;
    const isRealSwitch =
      lastProjectIdRef.current !== null && projectId !== null;
    lastProjectIdRef.current = projectId ?? null;
    if (!isRealSwitch) return;
    clearMessages();
    setConversationId(null);
    resetComposer();
    resetForConversationSwitch();
    lastAppliedToolCallIdRef.current = null;
  }, [
    clearMessages,
    lastAppliedToolCallIdRef,
    projectId,
    resetComposer,
    resetForConversationSwitch,
    setConversationId,
  ]);

  useEffect(() => {
    if (prevStreaming.current && !isStreaming && projectId) {
      void refreshConversations();
      if (conversationId && conversationId !== urlConversationId) {
        setSearchParams({ conversation: conversationId }, { replace: true });
      }
    }
    prevStreaming.current = isStreaming;
  }, [
    conversationId,
    isStreaming,
    projectId,
    refreshConversations,
    setSearchParams,
    urlConversationId,
  ]);

  useEffect(() => {
    if (!projectId) return;
    if (isStreaming) return;
    if (urlConversationId && autoLoadedRef.current.has(urlConversationId))
      return;
    if (urlConversationId && urlConversationId !== conversationId) {
      void loadConversation(urlConversationId);
    } else if (
      !urlConversationId &&
      conversationId &&
      !(urlWorkspaceKind && urlWorkspaceId)
    ) {
      clearMessages();
      setConversationId(null);
      resetComposer();
      resetForConversationSwitch();
      lastAppliedToolCallIdRef.current = null;
    }
  }, [
    clearMessages,
    conversationId,
    isStreaming,
    lastAppliedToolCallIdRef,
    loadConversation,
    projectId,
    resetComposer,
    resetForConversationSwitch,
    setConversationId,
    urlConversationId,
    urlWorkspaceKind,
    urlWorkspaceId,
  ]);

  return {
    autoLoadedRef,
    loadConversation,
    loadingConversation,
  };
}

export async function loadConversationWorkspace({
  convId,
  loadingConvRef,
  workspaceKind,
  workspaceId,
}: {
  convId: string;
  loadingConvRef: RefObject<string | null>;
  workspaceKind?: WorkspaceKind | null;
  workspaceId?: string | null;
}): Promise<WorkspaceTabsServerState | null> {
  // ``changeTabs`` keeps a view-as session's tabs on this screen instead of
  // saving them to a conversation the session may not change.
  if (workspaceKind && workspaceId) {
    return changeTabs(convId, {
      op: "open",
      workspaceKind,
      workspaceId,
      setActive: true,
    });
  }
  try {
    const payload = await apiFetch<{
      tabs: WorkspaceTabsServerState["tabs"];
      active_tab_id: string | null;
      seed: { workspace_kind: WorkspaceKind; workspace_id: string } | null;
    }>(`/research/conversations/${convId}/seed`);
    if (loadingConvRef.current !== convId) return null;
    if (payload.tabs.length > 0) {
      return {
        tabs: payload.tabs,
        active_tab_id: payload.active_tab_id,
      };
    } else if (payload.seed) {
      const opened = await changeTabs(convId, {
        op: "open",
        workspaceKind: payload.seed.workspace_kind,
        workspaceId: payload.seed.workspace_id,
        setActive: true,
      });
      if (loadingConvRef.current !== convId) return null;
      return opened;
    }
  } catch (err) {
    console.warn("Failed to hydrate conversation workspace seed", err);
  }
  return null;
}

/** The conversation does not exist for this person (deleted, or someone
 *  else's): the server answers 404 for both. */
function conversationIsGone(error: unknown): boolean {
  return error instanceof ApiRequestError && error.status === 404;
}
