import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { apiFetch } from "@/api/client";
import { useActiveProject } from "@/hooks/useActiveProject";
import { defineSourceText } from "@/lib/i18n";

export type WorkspaceKindNullable =
  | "network"
  | "document_workspace"
  | "transform"
  | "spreadsheet"
  | "publication"
  | "workflow_automation"
  | "ontology"
  | "app"
  | "model_studio"
  | null;

export interface ConversationSummary {
  id: string;
  title: string | null;
  starred?: boolean;
  created_at: string;
  updated_at: string;
  seeded_workspace_kind?: WorkspaceKindNullable;
  seeded_workspace_id?: string | null;
  /** ID of the conversation's currently-active workspace tab.
   *  ``null`` when no tabs are open. The full tab list lives at
   *  ``GET /research/conversations/{id}/tabs``. */
  active_tab_id?: string | null;
  /** Total messages, populated by the server's batched aggregate. */
  message_count?: number | null;
  /** Most recent message timestamp; distinct from ``updated_at``
   * which also bumps on rename / star. */
  last_message_at?: string | null;
}

interface ConversationsContextValue {
  conversations: ConversationSummary[];
  loadState: ConversationLoadState;
  error: string | null;
  ensureLoaded: () => Promise<void>;
  refresh: () => Promise<void>;
  deleteConversation: (id: string) => Promise<void>;
  deleteMany: (ids: string[]) => Promise<void>;
  renameConversation: (id: string, title: string) => Promise<void>;
  toggleStar: (id: string) => Promise<void>;
}

/** Mirror the server-side list ordering (starred DESC, updated_at
 *  DESC) so optimistic updates can partition the sidebar correctly
 *  without a round-trip. */
function sortConversations(rows: ConversationSummary[]): ConversationSummary[] {
  return [...rows].sort((a, b) => {
    const starDiff = Number(!!b.starred) - Number(!!a.starred);
    if (starDiff !== 0) return starDiff;
    return (b.updated_at ?? "").localeCompare(a.updated_at ?? "");
  });
}

const ConversationsContext = createContext<ConversationsContextValue | null>(
  null,
);

type InitialConversationLoad = "eager" | "manual";
type ConversationLoadState = "idle" | "loading" | "ready" | "error";

/**
 * Single source of truth for the conversations list. Mounted at the
 * app root so both the primary sidebar (which renders the list) and
 * ResearchView (which refreshes it after streaming) share state.
 *
 * The *active* conversation is held in the URL via
 * ``?conversation=<id>`` — not here — so link sharing and back/forward
 * work without extra sync.
 */
export function ConversationsProvider({
  children,
  initialLoad = "eager",
}: {
  children: ReactNode;
  initialLoad?: InitialConversationLoad;
}) {
  const { activeProjectId } = useActiveProject();
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [loadState, setLoadState] = useState<ConversationLoadState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [loadedProjectId, setLoadedProjectId] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setError(null);
    if (!activeProjectId) {
      setConversations([]);
      setLoadedProjectId(null);
      setLoadState("ready");
      return;
    }
    setLoadState("loading");
    try {
      const rows = await apiFetch<ConversationSummary[]>(
        `/research/conversations?project_id=${activeProjectId}`,
      );
      setConversations(rows);
      setLoadedProjectId(activeProjectId);
      setLoadState("ready");
    } catch (cause: unknown) {
      setConversations([]);
      setLoadedProjectId(activeProjectId);
      setLoadState("error");
      setError(
        cause instanceof Error && cause.message ? cause.message : defineSourceText("Could not load chats"),
      );
    }
  }, [activeProjectId]);

  const ensureLoaded = useCallback(async () => {
    if (loadState === "loading") return;
    if (
      (loadState === "ready" || loadState === "error") &&
      activeProjectId &&
      loadedProjectId === activeProjectId
    ) {
      return;
    }
    await refresh();
  }, [activeProjectId, loadedProjectId, loadState, refresh]);

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (cancelled) return;
      setConversations([]);
      setLoadedProjectId(null);
      setLoadState("idle");
      setError(null);
    });
    return () => {
      cancelled = true;
    };
  }, [activeProjectId]);

  useEffect(() => {
    if (initialLoad !== "eager") return;
    void Promise.resolve().then(() => ensureLoaded());
  }, [ensureLoaded, initialLoad]);

  const deleteConversation = useCallback(async (id: string) => {
    await apiFetch(`/research/conversations/${id}`, { method: "DELETE" });
    setConversations((prev) => prev.filter((c) => c.id !== id));
  }, []);

  // Bulk delete runs sequentially on purpose: the backend DELETE
  // cascades to messages, which can be expensive for a long chat, and
  // fanning out parallel deletes risks exhausting the DB pool on large
  // selections without helping overall wall time in any meaningful way.
  const deleteMany = useCallback(async (ids: string[]) => {
    const deleted: string[] = [];
    let firstError: unknown = null;
    for (const id of ids) {
      try {
        await apiFetch(`/research/conversations/${id}`, { method: "DELETE" });
        deleted.push(id);
      } catch (err) {
        // Keep the undeleted row in local state (e.g. a running conversation
        // the server 409s) so the sidebar matches server truth, and surface
        // the failure to the caller instead of swallowing it.
        if (firstError === null) firstError = err;
      }
    }
    if (deleted.length > 0) {
      setConversations((prev) => prev.filter((c) => !deleted.includes(c.id)));
    }
    if (firstError !== null) throw firstError;
  }, []);

  const renameConversation = useCallback(async (id: string, title: string) => {
    const trimmed = title.trim();
    // Snapshot the prior title so we can roll back if PATCH fails,
    // keeping optimistic feel without leaving a lie in the sidebar
    // when the server rejects.
    let priorTitle: string | null | undefined;
    setConversations((prev) =>
      prev.map((c) => {
        if (c.id !== id) return c;
        priorTitle = c.title;
        return { ...c, title: trimmed || null };
      }),
    );
    try {
      const updated = await apiFetch<ConversationSummary>(
        `/research/conversations/${id}`,
        {
          method: "PATCH",
          body: JSON.stringify({ title: trimmed }),
        },
      );
      setConversations((prev) => prev.map((c) => (c.id === id ? updated : c)));
    } catch (err) {
      if (priorTitle !== undefined) {
        const rollback = priorTitle;
        setConversations((prev) =>
          prev.map((c) => (c.id === id ? { ...c, title: rollback } : c)),
        );
      }
      throw err;
    }
  }, []);

  const toggleStar = useCallback(async (id: string) => {
    let nextStarred: boolean | undefined;
    setConversations((prev) => {
      const updated = prev.map((c) => {
        if (c.id !== id) return c;
        nextStarred = !c.starred;
        return { ...c, starred: nextStarred };
      });
      // Mirror the server's ``starred DESC, updated_at DESC`` order so
      // the row visibly moves between Starred and Recents on click,
      // without waiting for the PATCH round-trip.
      return sortConversations(updated);
    });
    if (nextStarred === undefined) return;
    try {
      const updated = await apiFetch<ConversationSummary>(
        `/research/conversations/${id}`,
        {
          method: "PATCH",
          body: JSON.stringify({ starred: nextStarred }),
        },
      );
      setConversations((prev) =>
        sortConversations(prev.map((c) => (c.id === id ? updated : c))),
      );
    } catch {
      // Roll back the optimistic flip if the server rejected it.
      setConversations((prev) =>
        sortConversations(
          prev.map((c) => (c.id === id ? { ...c, starred: !nextStarred } : c)),
        ),
      );
    }
  }, []);

  const value = useMemo(
    () => ({
      conversations,
      loadState,
      error,
      ensureLoaded,
      refresh,
      deleteConversation,
      deleteMany,
      renameConversation,
      toggleStar,
    }),
    [
      conversations,
      loadState,
      error,
      ensureLoaded,
      refresh,
      deleteConversation,
      deleteMany,
      renameConversation,
      toggleStar,
    ],
  );

  return (
    <ConversationsContext.Provider value={value}>
      {children}
    </ConversationsContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useConversations(): ConversationsContextValue {
  const ctx = useContext(ConversationsContext);
  if (!ctx)
    throw new Error(
      defineSourceText(
        "useConversations must be used within a ConversationsProvider",
      ),
    );
  return ctx;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useOptionalConversations(): ConversationsContextValue | null {
  return useContext(ConversationsContext);
}
