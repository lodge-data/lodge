import { useEffect, useState } from "react";
import { isFollowedChat } from "./begunChat";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { readActiveAssetPage, readAssetPages } from "@/modules/library-tabs/assetPagePaths";
import { libraryHref } from "@/modules/library-tabs/assetPageRoutes";
import { LazyWorkspaceTabSet, preloadAssetPage } from "@/modules/library-tabs/workbenchChunks";
import { useAssetTabsScope } from "@/modules/library-tabs/useAssetTabsScope";

interface WorkbenchRestore {
  conversationId: string | null;
  /** Page tabs saved for the conversation in this browser tab. */
  restoredPages: boolean;
  /** Nothing is restorable, so the workbench opens the Library. */
  fallbackToLibrary: boolean;
}

/** What the workbench reopens with, decided in the render its URL conversation
 *  finishes loading: the conversation's workspace tabs (server) and its page
 *  tabs (this browser tab's session storage). Decided once; later
 *  conversation switches keep the mounted split. */
export function useWorkbenchRestore({
  projectId,
  conversationId,
  urlConversationId,
  pendingUrlConversationLoad,
  hasWorkspaceTabs,
  requestedPage,
  explicitRequest,
  begunChat = null,
}: {
  projectId: string | null;
  conversationId: string | null;
  urlConversationId: string | null;
  pendingUrlConversationLoad: boolean;
  hasWorkspaceTabs: boolean;
  requestedPage: string | null;
  explicitRequest: boolean;
  /** The chat another page started and then opened here. */
  begunChat?: string | null;
}): WorkbenchRestore | null {
  // The URL names the conversation being restored before it has loaded.
  const { storageKey } = useAssetTabsScope(
    projectId,
    urlConversationId ?? conversationId,
  );
  const [restore, setRestore] = useState<WorkbenchRestore | null>(null);
  const [chunksReady, setChunksReady] = useState(false);
  // Restored pages gate controls on project access (New, People, ...). They
  // mount with it known instead of adding those controls after first paint.
  // A failed check does not hold the split; each page reports it.
  const entitlements = useProjectEntitlements(projectId);
  // A chat that began here gets its URL while the split still waits below. It
  // is the chat the person just started, not one being reopened. Neither is a
  // chat whose agent switched branch, which remounts this view.
  const [beganAsNewChat] = useState(
    urlConversationId === null ||
      urlConversationId === begunChat ||
      isFollowedChat(urlConversationId),
  );
  useEffect(() => {
    // Download the tab set and the page it is likely to select while the
    // conversation loads, so the restored split paints with its content
    // instead of suspense fallbacks.
    let live = true;
    const pages = projectId ? readAssetPages(storageKey, projectId) : [];
    const active = readActiveAssetPage(storageKey);
    const hrefs = [
      requestedPage,
      pages.find((page) => page.tabId === active)?.href,
      projectId ? libraryHref(projectId) : null,
    ].filter((href): href is string => !!href);
    // A failed download is the lazy surface's to report; it does not hold
    // the split.
    void Promise.allSettled([
      LazyWorkspaceTabSet.preload(),
      ...hrefs.map(preloadAssetPage),
    ]).then(() => {
      if (live) setChunksReady(true);
    });
    return () => {
      live = false;
    };
  }, [projectId, requestedPage, storageKey]);
  if (
    restore === null &&
    !pendingUrlConversationLoad &&
    chunksReady &&
    !entitlements.loading
  ) {
    const restoredPages =
      !!projectId &&
      !!conversationId &&
      readAssetPages(storageKey, projectId).length > 0;
    // The URL's conversation is restored, or it failed to load (it is no
    // longer pending and nothing replaced it). Either way the project opens on
    // its Library rather than an empty chat. A new chat (no conversation in
    // the URL) has nothing to fall back to.
    const settledOnUrlConversation = conversationId
      ? conversationId === urlConversationId
      : urlConversationId !== null;
    const fallbackToLibrary =
      !!projectId &&
      settledOnUrlConversation &&
      !beganAsNewChat &&
      !hasWorkspaceTabs &&
      !restoredPages &&
      !explicitRequest;
    setRestore({ conversationId, restoredPages, fallbackToLibrary });
  }
  return restore;
}
