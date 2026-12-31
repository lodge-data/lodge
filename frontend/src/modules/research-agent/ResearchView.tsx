import { useWorkbenchRestore } from "./useWorkbenchRestore";
import { useResearchWorkspaceCommand } from "./useResearchWorkspaceCommand";
import { ResearchConversationEntry } from "./ResearchConversationEntry";
import { useLibraryTabIntent } from "@/modules/library-tabs/useLibraryTabIntent";
import type { PageTabState } from "@/modules/library-tabs/WorkspaceTabSet";
import { queuedPromptFromText } from "./queuedPrompt";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useLocation, useNavigationType, useParams } from "react-router-dom";
import { Group, type PanelImperativeHandle } from "react-resizable-panels";
import { ResizeHandle } from "@/components/ui/resize-handle";
import { useResearchStream } from "@/hooks/useResearchStream";
import { toast } from "sonner";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useLatest } from "@/hooks/useLatest";
import { useIsMobile } from "@/hooks/useMediaQuery";
import { begunChatOf, isChatLeftOpen, noteChatOpen } from "./begunChat";
import { handedPromptOf } from "./handedPrompt";
import { useConversations } from "@/providers/ConversationsProvider";
import {
  stableStringify,
  useWorkspaceTabs,
  type WorkspaceKind,
  type WorkspaceType,
} from "@/hooks/useWorkspaceTabs";
import { ResearchChatControls, ShowChatButton } from "./ResearchChatControls";
import { ResearchChatPanel } from "./ResearchChatPanel";
import { useWaitingChat } from "./useWaitingChat";
import { ResearchWorkspacePane } from "./ResearchWorkspacePane";
import { useResearchConversationLoader } from "./useResearchConversationLoader";
import { useResearchComposerController } from "./useResearchComposerController";
import { useDeferredResearchCapabilities } from "./useDeferredResearchCapabilities";
import { useResearchCapabilityWarning } from "./researchCapabilityWarning";
import {
  useConversationLocatorFlash,
  useAgentPanelControl,
  useEmptyChatFallback,
  useWorkspaceLaunchLayout,
  useWorkspaceOpening,
  useInitialScrollToBottom,
  useResearchAutoScroll,
  useWorkspacePanelAutoSize,
} from "./useResearchViewDomEffects";
import { useResearchWorkspaceLifecycle } from "./useResearchWorkspaceLifecycle";
import { useResearchStopControl } from "./useResearchStopControl";
import { useResearchMessageReplay } from "./useResearchMessageReplay";
import { useClearResearchConversation } from "./useClearResearchConversation";
import { useResearchWorkspaceRoute } from "./useResearchWorkspaceRoute";
import { useActiveProjectAgentRun } from "@/modules/branches/useActiveProjectAgentRun";
import {
  extractWorkspaceId,
  formatWorkspaceContextBlock,
  typeToKind,
} from "./ResearchViewModel";
import { useI18n } from "@/lib/i18n";
import {
  ensureWorkspaceConversation,
  runWorkspaceTabOpenOnce,
  openConversationWorkspace,
} from "./workspaceTabRequests";
export function ResearchView() {
  return (
    <ResearchConversationEntry>
      <ResearchWorkbench />
    </ResearchConversationEntry>
  );
}
function ResearchWorkbench() {
  const { t: i18nT } = useI18n();
  const {
    messages,
    isStreaming,
    isStopping,
    conversationId,
    startResearch,
    stopResearch,
    reattachToRun,
    appendSteeringMessage,
    clearMessages,
    setMessages,
    setConversationId,
  } = useResearchStream();
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const { activeProjectId } = useActiveProject();
  const projectId = routeProjectId ?? activeProjectId;
  const { conversations, refresh: refreshConversations } = useConversations();
  const {
    searchParams,
    setSearchParams,
    urlConversationId,
    urlWorkspaceData,
    urlWorkspaceId,
    urlWorkspaceKind,
  } = useResearchWorkspaceRoute();
  const collapseAgentOnLaunch = searchParams.get("agent") === "closed";
  const initialWorkspaceDataByKeyRef = useRef(
    new Map<string, Record<string, unknown>>(),
  );
  const workspaceConversation = useRef(conversationId);
  useLayoutEffect(() => {
    workspaceConversation.current = conversationId;
  }, [conversationId]);
  const tabsApi = useWorkspaceTabs(conversationId ?? null);
  const {
    tabs,
    activeTabId,
    activeTab,
    closeTab,
    setActiveTab,
    reorder,
    pushSnapshot,
    goBack,
    canGoBack,
    hydrateFromServer,
    resetForConversationSwitch,
  } = tabsApi;
  const capabilities = useDeferredResearchCapabilities();
  const [conversationLoadErrorId, setConversationLoadErrorId] = useState<
    string | null
  >(null);
  const pendingUrlConversationLoad =
    !!urlConversationId &&
    urlConversationId !== conversationId &&
    conversationLoadErrorId !== urlConversationId;
  const location = useLocation();
  const restore = useWorkbenchRestore({
    projectId,
    conversationId,
    urlConversationId,
    pendingUrlConversationLoad,
    hasWorkspaceTabs: tabs.length > 0,
    requestedPage: searchParams.get("page"),
    explicitRequest:
      searchParams.has("page") ||
      searchParams.get("library") === "1" ||
      Boolean(urlWorkspaceKind && urlWorkspaceId),
    begunChat: begunChatOf(location.state),
  });
  const onePane = useIsMobile();
  const groupRef = useRef<HTMLDivElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const chatPanelRef = useRef<PanelImperativeHandle>(null);
  const workspacePanelRef = useRef<PanelImperativeHandle>(null);
  const [chatLeftOpen] = useState(() => isChatLeftOpen(urlConversationId));
  const {
    ready: layoutReady,
    chatCollapsed,
    setChatCollapsed,
    workspaceStartsOpen,
    workspaceDefaultSize,
    directWorkspaceLaunchRef,
  } = useWorkspaceLaunchLayout({
    urlWorkspaceKind,
    urlWorkspaceId,
    collapseAgentOnLaunch,
    libraryRequested: searchParams.get("library") === "1",
    pageRequested: searchParams.has("page"),
    restoredTabs: restore
      ? tabs.length > 0 || restore.restoredPages || restore.fallbackToLibrary
      : null,
    chatLeftOpen,
  });
  useEffect(() => {
    if (layoutReady && conversationId) noteChatOpen(conversationId, !chatCollapsed);
  }, [chatCollapsed, conversationId, layoutReady]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pageState, setPageState] = useState<PageTabState>({
    hasPages: false,
    active: null,
  });
  const { warning: capabilityWarning, dismissWarning } =
    useResearchCapabilityWarning(capabilities, projectId);

  useActiveProjectAgentRun({
    conversationId,
    isStreaming,
    projectId,
    stopResearch,
  });
  const { refsByTabId, activeRefs, lastAppliedToolCallIdRef } =
    useResearchWorkspaceLifecycle({
      conversationId,
      urlConversationId,
      urlWorkspaceKind,
      urlWorkspaceId,
      urlWorkspaceData,
      initialWorkspaceDataByKeyRef,
      tabs,
      activeTab,
      activeTabId,
      messages,
      openTab: (args) =>
        openWorkspaceTabForCurrentConversation(
          args.workspaceKind,
          args.workspaceId,
          args.setActive,
          args.initialData,
        ),
      pushSnapshot,
      hydrateFromServer,
    });
  const clearConversationData = useClearResearchConversation({
    conversationId,
    isStreaming,
    stopResearch,
    clearMessages,
    setConversationId,
    refreshConversations,
  });
  const activeTabContext = useCallback(() => {
    if (pageState.active)
      return `Active asset page: ${pageState.active.label}\n${pageState.active.href}`;
    if (!activeTab) return null;
    const live =
      refsByTabId.get(activeTab.tabId)?.contextRef.current?.() ??
      activeTab.workspaceData;
    return formatWorkspaceContextBlock(activeTab.workspaceType, live);
  }, [activeTab, pageState.active, refsByTabId]);
  const handleStopResearch = useResearchStopControl(stopResearch);
  const composer = useResearchComposerController({
    projectId,
    conversationId: urlConversationId ?? conversationId,
    pendingUrlConversationLoad,
    activeWorkflowAutomation:
      activeTab?.workspaceKind === "workflow_automation",
    isStreaming,
    activeTabContext,
    ensureConversation: ensureConversationForWorkspaceTabs,
    refreshActiveWorkspace: activeRefs?.refreshRef.current ?? undefined,
    startResearch,
    clearConversationContext: clearConversationData,
    appendSteeringMessage,
  });
  const { autoLoadedRef, loadingConversation } = useResearchConversationLoader({
    projectId,
    conversationId,
    urlConversationId,
    urlWorkspaceKind,
    urlWorkspaceId,
    isStreaming,
    conversations,
    setMessages,
    clearMessages,
    setConversationId,
    refreshConversations,
    setSearchParams,
    resetForConversationSwitch,
    hydrateFromServer,
    lastAppliedToolCallIdRef,
    setConversationLoadErrorId,
    resetComposer: composer.resetComposer,
    clearQueuedPrompts: () => composer.setQueuedPrompts([]),
    restoreComposer: composer.restoreComposer,
    reattachToRun,
    startResearch,
  });
  const waitingFor = useWaitingChat({
    conversationId,
    isStreaming,
    reattachToRun,
    setMessages,
  });

  /** The chat's conversation, created when there is none yet. ``dropParams``
   *  leave the URL in the same update that records the new conversation:
   *  the route's setter reads the URL as of this render, so a second update
   *  in the same tick would undo the first. */
  async function ensureConversationForWorkspaceTabs(
    dropParams: readonly string[] = [],
  ): Promise<string> {
    return ensureWorkspaceConversation({
      conversationId: workspaceConversation.current,
      urlConversationId,
      projectId,
      forceNew: searchParams.get("new") === "1",
      select: (id) => {
        workspaceConversation.current = id;
        setConversationId(id);
      },
      onCreated: (id) => {
        autoLoadedRef.current.add(id);
        setSearchParams(
          (previous) => {
            const next = new URLSearchParams(previous);
            next.set("conversation", id);
            for (const name of dropParams) next.delete(name);
            return next;
          },
          { replace: true },
        );
        void refreshConversations();
      },
    });
  }

  async function openWorkspaceTabForCurrentConversation(
    kind: WorkspaceKind,
    workspaceId: string,
    setActive = true,
    initialData?: Record<string, unknown>,
    newTab = false,
  ): Promise<void> {
    const convId = await ensureConversationForWorkspaceTabs();
    const openKey = `${projectId ?? "none"}:${convId}:${kind}:${workspaceId}:${String(setActive)}:${stableStringify(initialData ?? null)}`;
    const open = () =>
      openConversationWorkspace({
        convId,
        kind,
        workspaceId,
        setActive,
        initialData,
        newTab,
        initialDataByKey: initialWorkspaceDataByKeyRef.current,
        isCurrent: () => workspaceConversation.current === convId,
        hydrateFromServer,
        pushSnapshot,
      });
    return newTab ? open() : runWorkspaceTabOpenOnce(openKey, open);
  }

  const openWorkspaceTabRef = useLatest(openWorkspaceTabForCurrentConversation);
  const handleExpand = useCallback(
    (type: WorkspaceType, data: Record<string, unknown>) => {
      if (!type) return;
      const kind = typeToKind(type);
      const workspaceId = extractWorkspaceId(type, data);
      if (!kind || !workspaceId) return;
      const initialData = type === "model_studio" ? data : undefined;
      void openWorkspaceTabRef
        .current(kind, workspaceId, true, initialData)
        .catch((err) => {
          toast.error(
            err instanceof Error ? err.message : i18nT("Failed to open tab"),
          );
        });
    },
    [i18nT, openWorkspaceTabRef],
  );

  const { setInput: setComposerInput, queuePrompt } = composer;
  const { handleEditMessage, handleRetryMessage } = useResearchMessageReplay({
    messages,
    conversationId,
    projectId,
    isStreaming,
    setMessages,
    startResearch,
    setComposerInput,
    queuePrompt,
  });

  const handleWorkspaceCommand = useResearchWorkspaceCommand({
    activePage: Boolean(pageState.active),
    activeTabId,
    activeRefs,
    tabs,
    refsByTabId,
    closeTab,
  });

  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const flashedConversationLocatorRef = useRef<string | null>(null);
  const libraryRequested = searchParams.get("library") === "1";
  // Restored facts describe one conversation; another one starts fresh.
  const restoredHere =
    restore?.conversationId === conversationId ? restore : null;
  const fallbackToLibrary = !!restoredHere?.fallbackToLibrary;
  const tabsOpen =
    tabs.length > 0 ||
    pageState.hasPages ||
    libraryRequested ||
    searchParams.has("page") ||
    // The tab set reports its restored pages after it mounts; the split it
    // mounts in must already account for them.
    !!restoredHere?.restoredPages ||
    fallbackToLibrary;
  const workspacePending =
    directWorkspaceLaunchRef.current && workspaceStartsOpen;
  const openingWorkspace = useWorkspaceOpening({
    launchKey: `${urlConversationId ?? conversationId}:${urlWorkspaceKind}:${urlWorkspaceId}`,
    requested: Boolean(urlWorkspaceKind && urlWorkspaceId),
    ready:
      !loadingConversation &&
      tabs.some(
        (tab) =>
          tab.workspaceKind === urlWorkspaceKind &&
          tab.workspaceId === urlWorkspaceId,
      ),
    failed: Boolean(conversationLoadErrorId),
  });
  useLibraryTabIntent({
    projectId,
    conversationId,
    urlConversationId,
    libraryRequested,
    hasPages: pageState.hasPages,
    setSearchParams,
    refreshConversations,
  });
  useResearchAutoScroll({
    messages,
    scrollContainerRef,
    messagesEndRef,
    mounted: layoutReady,
  });
  useInitialScrollToBottom({
    conversationId,
    loadingConversation,
    messages,
    scrollContainerRef,
  });
  useConversationLocatorFlash({
    conversationId,
    loadingConversation,
    messages,
    scrollContainerRef,
    flashedConversationLocatorRef,
  });
  useWorkspacePanelAutoSize({
    chatPanelRef,
    chatCollapsed,
    groupRef,
    workspacePanelRef,
    tabsOpen: tabsOpen || workspacePending,
    pickerOpen,
    onePane,
  });
  const { closeAgentPanel, openAgentPanel } = useAgentPanelControl({
    groupRef,
    chatPanelRef,
    directWorkspaceLaunchRef,
    tabsOpen,
    onePane,
  });
  // With one pane on screen, a page the person goes to replaces the chat, or
  // their tap would change something they cannot see. A tab the agent opens
  // is not a navigation, so it leaves the chat they are reading in place.
  const navigationType = useNavigationType();
  const wentToWorkspace =
    navigationType === "PUSH" &&
    (searchParams.has("page") || Boolean(urlWorkspaceId));
  const wentToWorkspaceLatest = useLatest(wentToWorkspace);
  useEffect(() => {
    if (onePane && wentToWorkspaceLatest.current) closeAgentPanel();
  }, [closeAgentPanel, location.key, onePane, wentToWorkspaceLatest]);

  // A prompt handed over by a link (the project home's ask bar, Setup):
  // ``?q=`` is consumed exactly once and stripped from the URL, so a
  // reload or share of the link cannot re-ask it. The chat opens so the
  // person sees it being answered, unless the link asked for the
  // workspace alone (``agent=closed``).
  //
  // Into an existing chat it waits until that chat is on screen, then
  // joins the composer's queue (which sends the moment the stream is
  // idle). A new chat (``new=1``) has none yet: it is created and the
  // prompt sent straight away, as the composer sends a first message, so
  // the run is streaming before the loader can mistake the new chat for
  // one the URL left.
  //
  // Only a prompt the app itself handed over (see handedPrompt) is sent
  // unasked. A ``?q=`` from anywhere else, such as a link on another
  // site, only fills the composer: the person reads it and sends it.
  // The handed prompt is remembered from the navigation that carried it,
  // since rewriting the URL (selecting a chat) drops history state.
  const handedPromptRef = useRef<string | null>(null);
  useEffect(() => {
    const handed = handedPromptOf(location.state);
    if (handed !== null) handedPromptRef.current = handed;
  }, [location.state]);
  const urlPromptConsumedRef = useRef(false);
  const urlPrompt = searchParams.get("q");
  const urlPromptStartsNewChat =
    !urlConversationId && searchParams.get("new") === "1";
  const urlPromptLatest = useLatest({
    ensureConversation: ensureConversationForWorkspaceTabs,
    startResearch,
  });
  useEffect(() => {
    if (!urlPrompt || urlPromptConsumedRef.current || !projectId) return;
    // A new chat waits for the loader to let go of the chat that was open,
    // or ensureConversation would hand back that one.
    const createChat = urlPromptStartsNewChat && !conversationId;
    const queueIntoOpenChat =
      !urlPromptStartsNewChat &&
      Boolean(conversationId) &&
      conversationId === urlConversationId;
    if (!createChat && !queueIntoOpenChat) return;
    urlPromptConsumedRef.current = true;
    if (!collapseAgentOnLaunch) openAgentPanel();
    const send = handedPromptRef.current === urlPrompt;
    handedPromptRef.current = null;
    if (!send) {
      setComposerInput(urlPrompt);
      setSearchParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          next.delete("q");
          return next;
        },
        { replace: true },
      );
      return;
    }
    if (queueIntoOpenChat && conversationId) {
      queuePrompt(queuedPromptFromText(urlPrompt, conversationId));
      setSearchParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          next.delete("q");
          return next;
        },
        { replace: true },
      );
      return;
    }
    const { ensureConversation, startResearch: start } = urlPromptLatest.current;
    ensureConversation(["q"])
      .then((id) => start(urlPrompt, projectId, id, { displayText: urlPrompt }))
      .catch((error: unknown) => {
        toast.error(
          error instanceof Error ? error.message : i18nT("Could not start the chat"),
        );
      });
  }, [
    collapseAgentOnLaunch,
    conversationId,
    i18nT,
    openAgentPanel,
    projectId,
    queuePrompt,
    setComposerInput,
    setSearchParams,
    urlConversationId,
    urlPrompt,
    urlPromptLatest,
    urlPromptStartsNewChat,
  ]);

  useEmptyChatFallback({
    tabsOpen,
    pickerOpen,
    chatCollapsed,
    workspacePending,
    loadingConversation,
    openAgentPanel,
  });

  const clearConversationContext = useCallback(async () => {
    composer.resetComposer();
    await clearConversationData();
  }, [clearConversationData, composer]);

  const chatControls = (
    <ResearchChatControls
      centered={!tabsOpen}
      disabled={isStreaming || pendingUrlConversationLoad}
      tabsOpen={tabsOpen}
      pickerOpen={pickerOpen}
      hasConversation={Boolean(conversationId)}
      hasMessages={messages.length > 0}
      onClear={() => void clearConversationContext()}
      onOpenPicker={() => setPickerOpen(true)}
      onClose={closeAgentPanel}
    />
  );
  if (!layoutReady) {
    // The split's sizes and the selected tab depend on what the conversation
    // restores. Mounting before that paints a default layout and then
    // corrects it on screen.
    return (
      <div
        className="h-full"
        aria-busy="true"
        aria-label={i18nT("Loading chat")}
      />
    );
  }
  return (
    <Group
      orientation="horizontal"
      className="h-full min-h-0"
      elementRef={groupRef}
    >
      <ResearchChatPanel
        chatCollapsed={chatCollapsed}
        panelRef={chatPanelRef}
        centered={!tabsOpen}
        dragDepth={composer.agentPanelDragDepth}
        dragHandlers={composer.dragHandlers}
        scrollContainerRef={scrollContainerRef}
        chatControls={chatControls}
        capabilityWarning={capabilityWarning?.message ?? null}
        onDismissCapabilityWarning={dismissWarning}
        loadingConversation={loadingConversation}
        messages={messages}
        messagesEndRef={messagesEndRef}
        projectId={projectId}
        setChatCollapsed={setChatCollapsed}
        composer={composer}
        pendingUrlConversationLoad={pendingUrlConversationLoad}
        isStreaming={isStreaming}
        isStopping={isStopping}
        waitingFor={waitingFor ?? null}
        conversationId={conversationId}
        onExpand={(type, data) => {
          handleExpand(type, data);
          if (onePane) closeAgentPanel();
        }}
        onWorkspaceCommand={handleWorkspaceCommand}
        onRetry={handleRetryMessage}
        onEdit={handleEditMessage}
        onStop={handleStopResearch}
      />

      {!onePane && <ResizeHandle />}

      <ResearchWorkspacePane
        panelRef={workspacePanelRef}
        defaultSize={workspaceDefaultSize}
        groupRef={groupRef}
        keepOpen={tabsOpen && (!onePane || chatCollapsed)}
        tabsOpen={tabsOpen}
        openingWorkspace={openingWorkspace}
        libraryRequested={libraryRequested}
        fallbackToLibrary={fallbackToLibrary}
        onPageState={setPageState}
        tabs={tabs}
        activeTabId={activeTabId}
        projectId={projectId}
        conversationId={conversationId}
        pickerOpen={pickerOpen}
        refsByTabId={refsByTabId}
        pushSnapshot={pushSnapshot}
        goBack={goBack}
        canGoBack={canGoBack}
        setPickerOpen={setPickerOpen}
        setActiveTab={setActiveTab}
        closeTab={closeTab}
        reorder={reorder}
        openWorkspaceTab={openWorkspaceTabForCurrentConversation}
        headerLeading={
          chatCollapsed ? <ShowChatButton onClick={openAgentPanel} /> : null
        }
      />
    </Group>
  );
}
