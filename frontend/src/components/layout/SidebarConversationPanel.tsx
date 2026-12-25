import { lazy, Suspense, useCallback, useMemo, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useActiveProject } from "@/hooks/useActiveProject";
import {
  ConversationsProvider,
  useConversations,
  type ConversationSummary,
} from "@/providers/ConversationsProvider";
import { useConfirm } from "@/providers/ConfirmProvider";
import { GroupLabel } from "@/components/ui/group-label";
import {
  SELECT_TOGGLE,
  SidebarChatListSkeleton,
} from "@/components/layout/SidebarChatListSkeleton";
import { BrandedLogo } from "@/components/BrandedLogo";
import { Button } from "@/components/ui/button";
import { showErrorToast } from "@/lib/toastBus";
import { ShellTrashIcon } from "@/components/layout/ShellIcons";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

const ConversationSection = lazy(() =>
  import("./SidebarConversations").then((module) => ({
    default: module.ConversationSection,
  })),
);

export function SidebarConversationPanelWithProvider({
  initialLoad,
}: {
  initialLoad: "eager" | "manual";
}) {
  return (
    <ConversationsProvider initialLoad={initialLoad}>
      <SidebarConversationPanel />
    </ConversationsProvider>
  );
}

function SidebarConversationPanel() {
  const { t: i18nT } = useI18n();
  const {
    conversations,
    deleteConversation: deleteConv,
    deleteMany,
    renameConversation,
    toggleStar,
    loadState,
    error,
    refresh,
  } = useConversations();
  const confirm = useConfirm();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const { activeProjectId } = useActiveProject();
  const onResearchPath =
    location.pathname === "/research" ||
    location.pathname.endsWith("/research");
  const activeConversationId = onResearchPath
    ? searchParams.get("conversation")
    : null;
  const researchPath = activeProjectId
    ? `/projects/${activeProjectId}/research`
    : "/research";

  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [selectMode, setSelectMode] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const exitSelectMode = useCallback(() => {
    setSelectMode(false);
    setSelected(new Set());
  }, []);

  const handlePickConversation = (id: string) => {
    if (selectMode) {
      setSelected((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      });
      return;
    }
    navigate(`${researchPath}?conversation=${id}`);
  };

  const handleDelete = async (id: string) => {
    const ok = await confirm({
      title: i18nT("Delete conversation?"),
      description: i18nT("This cannot be undone."),
    });
    if (!ok) return;
    try {
      await deleteConv(id);
      if (id === activeConversationId) navigate(researchPath);
    } catch (err) {
      showErrorToast(
        err instanceof Error ? err.message : "Failed to delete conversation",
      );
    }
  };

  const handleBulkDelete = async () => {
    if (selected.size === 0) return;
    const ok = await confirm({
      title: defineText("Delete {value0} conversation{value1}?", {
        value0: selected.size,
        value1: selected.size === 1 ? "" : "s",
      }),
      description: i18nT("This cannot be undone."),
    });
    if (!ok) return;
    const ids = Array.from(selected);
    try {
      await deleteMany(ids);
      if (activeConversationId && ids.includes(activeConversationId)) {
        navigate(researchPath);
      }
    } catch (err) {
      showErrorToast(
        err instanceof Error ? err.message : "Failed to delete conversations",
      );
    } finally {
      exitSelectMode();
    }
  };

  const handleRenameCommit = async (id: string, title: string) => {
    setRenamingId(null);
    try {
      await renameConversation(id, title);
    } catch (err) {
      showErrorToast(
        err instanceof Error ? err.message : "Failed to rename conversation",
      );
    }
  };

  const handleToggleStar = async (id: string) => {
    try {
      await toggleStar(id);
    } catch (err) {
      showErrorToast(
        err instanceof Error ? err.message : "Failed to update star",
      );
    }
  };

  const { starred, recents } = useMemo(() => {
    const starredList: ConversationSummary[] = [];
    const recentsList: ConversationSummary[] = [];
    for (const c of conversations) {
      if (c.starred) starredList.push(c);
      else recentsList.push(c);
    }
    return { starred: starredList, recents: recentsList };
  }, [conversations]);

  if (loadState !== "ready" && loadState !== "error" && !conversations.length) {
    return <SidebarChatListSkeleton />;
  }

  return (
    <>
      {conversations.length > 0 && (
        <div className="mt-3 flex items-center justify-between pr-2">
          <GroupLabel className="w-auto">
            {selectMode
              ? i18nT("{value0} selected", { value0: selected.size })
              : i18nT("Chats")}
          </GroupLabel>
          {selectMode ? (
            <button
              type="button"
              onClick={exitSelectMode}
              className={SELECT_TOGGLE}
            >
              {i18nT("Cancel")}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setSelectMode(true)}
              className={SELECT_TOGGLE}
            >
              {i18nT("Select")}
            </button>
          )}
        </div>
      )}
      <nav className="scrollbar-none mt-1 min-h-0 flex-1 overflow-y-auto px-1.5 pb-2">
        {loadState === "error" ? (
          <div className="px-2 py-2">
            <p
              role="alert"
              className="max-h-24 overflow-y-auto break-words text-caption text-destructive"
            >
              {error ?? i18nT("Could not load chats")}
            </p>
            <Button size="sm" variant="ghost" onClick={() => void refresh()}>
              {i18nT("Retry")}
            </Button>
          </div>
        ) : conversations.length === 0 ? (
          <ChatListPlaceholder
            label={defineSourceText("No conversations yet")}
          />
        ) : (
          <Suspense fallback={null}>
            {starred.length > 0 && (
              <ConversationSection
                label={defineSourceText("Starred")}
                items={starred}
                activeId={activeConversationId}
                renamingId={renamingId}
                selectMode={selectMode}
                selected={selected}
                onPick={handlePickConversation}
                onStartRename={(id) => {
                  setRenamingId(id);
                  exitSelectMode();
                }}
                onCommitRename={handleRenameCommit}
                onCancelRename={() => setRenamingId(null)}
                onToggleStar={handleToggleStar}
                onDelete={handleDelete}
              />
            )}
            {recents.length > 0 && (
              <ConversationSection
                label={
                  starred.length > 0 ? defineSourceText("Recents") : undefined
                }
                items={recents}
                activeId={activeConversationId}
                renamingId={renamingId}
                selectMode={selectMode}
                selected={selected}
                onPick={handlePickConversation}
                onStartRename={(id) => {
                  setRenamingId(id);
                  exitSelectMode();
                }}
                onCommitRename={handleRenameCommit}
                onCancelRename={() => setRenamingId(null)}
                onToggleStar={handleToggleStar}
                onDelete={handleDelete}
              />
            )}
          </Suspense>
        )}
      </nav>
      {selectMode && selected.size > 0 && (
        <div className="border-t border-border bg-sidebar-accent/40 px-3 py-2">
          <Button
            variant="destructive"
            size="sm"
            className="w-full"
            onClick={handleBulkDelete}
          >
            <ShellTrashIcon className="h-3.5 w-3.5" />
            {i18nT("Delete {value0}", { value0: selected.size })}
          </Button>
        </div>
      )}
    </>
  );
}

export function ChatListPlaceholder({
  label = defineSourceText("Chats"),
}: {
  label?: string;
}) {
  return (
    <div className="px-2 py-4 text-center">
      <BrandedLogo
        className="mx-auto mb-1.5 h-4 max-w-12 object-contain opacity-60"
        fallbackClassName="mx-auto mb-1.5 h-4 w-4 opacity-50"
      />
      <p className="text-caption text-muted-foreground">{label}</p>
    </div>
  );
}
