import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from "react";
import type { ChatMessage } from "@/hooks/useResearchStream";
import type { PanelImperativeHandle } from "react-resizable-panels";
import {
  cssEscape,
  flagPanelAnimation,
  parseConversationLocatorFromUrl,
  readLocatorString,
} from "./ResearchViewModel";
import {
  CHAT_OPEN_SIZE,
  shouldNormalizeChatOpenPercent,
} from "./researchViewConstants";
import { openWorkspacePanel } from "./workspacePanelSizing";

// Frames to keep re-checking an open write the library has not applied yet
// (its own ResizeObserver re-derives constraints a frame after the group is
// first measured). Past this, only a group resize triggers another attempt.
const WORKSPACE_OPEN_FRAME_RETRIES = 3;

// Scrolling this far up hands control back to the reader. Small, because
// scrolling up at all is an intent to read something.
const RELEASE_FOLLOW_PX = 24;
// Returning this close to the bottom resumes following. Slightly larger so
// the latch is reachable without landing on the exact final pixel.
const RELATCH_FOLLOW_PX = 48;

export function useResearchAutoScroll({
  messages,
  scrollContainerRef,
  messagesEndRef,
  mounted,
}: {
  messages: ChatMessage[];
  scrollContainerRef: RefObject<HTMLDivElement | null>;
  messagesEndRef: RefObject<HTMLDivElement | null>;
  /** The chat panel is rendered, so its scroll container exists. */
  mounted: boolean;
}) {
  // Whether the reader is parked at the bottom and wants to be carried along.
  // Set by the reader's own scrolling, never by ours, so following is a state
  // they control rather than something re-decided on every tick.
  const followingRef = useRef(true);

  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container) return;
    const onScroll = () => {
      const distanceFromBottom =
        container.scrollHeight - container.scrollTop - container.clientHeight;
      // Asymmetric on purpose. Scrolling up at all releases the view; it only
      // re-latches once the reader comes back to the very bottom. A single
      // symmetric threshold is what made this feel like a fight: any scroll
      // that landed inside the band was immediately undone by the next tick.
      if (followingRef.current) {
        if (distanceFromBottom > RELEASE_FOLLOW_PX)
          followingRef.current = false;
      } else if (distanceFromBottom <= RELATCH_FOLLOW_PX) {
        followingRef.current = true;
      }
    };
    container.addEventListener("scroll", onScroll, { passive: true });
    return () => container.removeEventListener("scroll", onScroll);
  }, [mounted, scrollContainerRef]);

  useEffect(() => {
    if (!followingRef.current) return;
    const container = scrollContainerRef.current;
    if (!container) return;
    // Instant, not smooth. A streaming turn replaces the message array many
    // times a second, and a smooth scroll per tick queues animations that
    // overlap each other and the reader's own wheel input.
    container.scrollTop = container.scrollHeight;
  }, [messages, messagesEndRef, mounted, scrollContainerRef]);
}

/** Jump to the newest message when a conversation's transcript first
 * hydrates (page refresh, conversation switch). The follow-scroll above
 * only engages near the bottom, so without this a reloaded chat opens
 * at the top of the transcript. Deep links that target a specific
 * message (conversation locator with message_id) win - the flash
 * effect scrolls there instead. */
export function useInitialScrollToBottom({
  conversationId,
  loadingConversation,
  messages,
  scrollContainerRef,
}: {
  conversationId: string | null;
  loadingConversation: boolean;
  messages: ChatMessage[];
  scrollContainerRef: RefObject<HTMLDivElement | null>;
}) {
  const scrolledForRef = useRef<string | null>(null);
  // Depend on length, not array identity: every streaming tick replaces
  // the array, and an identity dep would tear down the pin interval
  // mid-hydration long before its 6s window.
  const hasMessages = messages.length > 0;
  useEffect(() => {
    if (loadingConversation || !hasMessages) return;
    const key = conversationId ?? "draft";
    if (scrolledForRef.current === key) return;
    scrolledForRef.current = key;
    const locator = parseConversationLocatorFromUrl();
    if (readLocatorString(locator, "message_id")) return;
    // Pin the viewport to the newest message while the transcript
    // hydrates. The chat pane remounts during hydration (a fresh
    // scroll node starts at scrollTop 0) and cards/accordions keep
    // growing the content for seconds, so the pin re-reads the CURRENT
    // container from the ref every tick instead of capturing one node.
    // A user scrolling up (observed position well above where we last
    // pinned) releases it immediately; it self-expires once settled.
    let lastPinned = -1;
    const tick = () => {
      const container = scrollContainerRef.current;
      if (!container) return true;
      if (lastPinned >= 0 && container.scrollTop < lastPinned - 200) {
        return false; // user scrolled up - stop
      }
      container.scrollTop = container.scrollHeight;
      lastPinned = container.scrollTop;
      return true;
    };
    tick();
    const interval = setInterval(() => {
      if (!tick()) clearInterval(interval);
    }, 200);
    const expire = setTimeout(() => clearInterval(interval), 6000);
    return () => {
      clearInterval(interval);
      clearTimeout(expire);
    };
  }, [conversationId, loadingConversation, hasMessages, scrollContainerRef]);
}

export function useConversationLocatorFlash({
  conversationId,
  loadingConversation,
  messages,
  scrollContainerRef,
  flashedConversationLocatorRef,
}: {
  conversationId: string | null;
  loadingConversation: boolean;
  messages: ChatMessage[];
  scrollContainerRef: RefObject<HTMLDivElement | null>;
  flashedConversationLocatorRef: RefObject<string | null>;
}) {
  useEffect(() => {
    if (loadingConversation || messages.length === 0) return;
    const locator = parseConversationLocatorFromUrl();
    const messageId = readLocatorString(locator, "message_id");
    if (!messageId) return;
    const claimId = readLocatorString(locator, "claim_id") ?? "";
    const flashKey = `${conversationId ?? ""}:${messageId}:${claimId}:${String(
      locator?.start_offset ?? "",
    )}:${String(locator?.end_offset ?? "")}`;
    if (flashedConversationLocatorRef.current === flashKey) return;

    const container = scrollContainerRef.current;
    const target = container?.querySelector<HTMLElement>(
      `[data-message-id="${cssEscape(messageId)}"]`,
    );
    if (!target) return;
    flashedConversationLocatorRef.current = flashKey;
    target.scrollIntoView({ block: "center", behavior: "smooth" });
    target.classList.add("lineage-flash");
    const timer = setTimeout(() => {
      target.classList.remove("lineage-flash");
    }, 1800);
    return () => {
      clearTimeout(timer);
      target.classList.remove("lineage-flash");
    };
  }, [
    conversationId,
    flashedConversationLocatorRef,
    loadingConversation,
    messages,
    scrollContainerRef,
  ]);
}

export function useWorkspacePanelAutoSize({
  chatPanelRef,
  chatCollapsed,
  groupRef,
  workspacePanelRef,
  tabsOpen,
  pickerOpen,
  onePane = false,
}: {
  /** The screen fits one pane, so an open chat keeps all of it. */
  onePane?: boolean;
  chatPanelRef?: RefObject<PanelImperativeHandle | null>;
  chatCollapsed?: boolean;
  groupRef: RefObject<HTMLDivElement | null>;
  workspacePanelRef: RefObject<PanelImperativeHandle | null>;
  tabsOpen: boolean;
  pickerOpen: boolean;
}) {
  // A layout effect, applied synchronously: the open size must not wait on
  // requestAnimationFrame, which never fires in a background tab or an
  // occluded window. That wait is what left a reloaded pane collapsed to a
  // sliver with its tabs already rendered inside it.
  useLayoutEffect(() => {
    const group = groupRef.current;
    let rafId: number | null = null;
    let observer: ResizeObserver | null = null;
    const stop = () => {
      observer?.disconnect();
      observer = null;
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = null;
    };
    if (onePane && !chatCollapsed && !pickerOpen) return stop;
    if (tabsOpen || pickerOpen) {
      let frameRetries = 0;
      const open = () => {
        const panel = workspacePanelRef.current;
        if (!panel) return false;
        const opened = openWorkspacePanel(
          panel,
          group,
          (measured) => {
            if (!chatCollapsed) flagPanelAnimation(measured);
          },
          chatCollapsed || onePane ? "100%" : undefined,
        );
        if (opened && (chatCollapsed || onePane)) chatPanelRef?.current?.collapse();
        return opened;
      };
      const retryNextFrame = () => {
        if (frameRetries >= WORKSPACE_OPEN_FRAME_RETRIES) return;
        frameRetries += 1;
        rafId = requestAnimationFrame(() => {
          rafId = null;
          if (open()) stop();
          else retryNextFrame();
        });
      };
      if (!open()) {
        // The group has not been laid out or the panel has not registered.
        // Retry when the group gets a size, and for a few frames in case the
        // library is a frame behind; whichever lands first stops the rest.
        if (group && typeof ResizeObserver !== "undefined") {
          observer = new ResizeObserver(() => {
            if (rafId !== null) return;
            rafId = requestAnimationFrame(() => {
              rafId = null;
              if (open()) stop();
            });
          });
          observer.observe(group);
        }
        retryNextFrame();
      }
    } else {
      const panel = workspacePanelRef.current;
      if (panel && !panel.isCollapsed()) {
        flagPanelAnimation(group);
        panel.collapse();
      }
    }
    return stop;
  }, [
    chatCollapsed,
    chatPanelRef,
    groupRef,
    onePane,
    pickerOpen,
    tabsOpen,
    workspacePanelRef,
  ]);
}

/** Reveal the split by clipping its contents. Rewrapping a transcript or resizing
 * an embedded workspace on every animation frame is expensive. */
function holdPanelContentWidths(group: HTMLElement | null, chatPercent: number) {
  if (!group || chatPercent <= 0 || !Number.isFinite(chatPercent)) return;
  const handle = group.querySelector<HTMLElement>(":scope > [data-separator]");
  const available = group.clientWidth - (handle?.offsetWidth ?? 0);
  group.style.setProperty("--sliding-chat-width", `${available * chatPercent / 100}px`);
  group.style.setProperty("--sliding-workspace-width", `${available}px`);
}

export function useAgentPanelControl({
  groupRef,
  chatPanelRef,
  directWorkspaceLaunchRef,
  tabsOpen,
  onePane = false,
}: {
  groupRef: RefObject<HTMLDivElement | null>;
  chatPanelRef: RefObject<PanelImperativeHandle | null>;
  directWorkspaceLaunchRef: RefObject<boolean>;
  tabsOpen: boolean;
  /** The screen fits one pane, so opening the chat covers the workspace. */
  onePane?: boolean;
}) {
  const open = useCallback(() => {
    const panel = chatPanelRef.current;
    if (!panel) return;
    const group = groupRef.current;
    flagPanelAnimation(group);
    panel.expand();
    if (onePane) panel.resize("100%");
    else if (shouldNormalizeChatOpenPercent(panel.getSize().asPercentage)) {
      panel.resize(CHAT_OPEN_SIZE);
    }
    holdPanelContentWidths(group, panel.getSize().asPercentage);
  }, [chatPanelRef, groupRef, onePane]);

  const close = useCallback(() => {
    const group = groupRef.current;
    const panel = chatPanelRef.current;
    if (!panel) return;
    flagPanelAnimation(group);
    holdPanelContentWidths(group, panel.getSize().asPercentage);
    panel.collapse();
  }, [chatPanelRef, groupRef]);

  useEffect(() => {
    if (!tabsOpen || !directWorkspaceLaunchRef.current) return;
    directWorkspaceLaunchRef.current = false;
    chatPanelRef.current?.collapse();
  });

  return { closeAgentPanel: close, openAgentPanel: open };
}

/** Keep an intentional workspace launch stable while its tabs are being restored. */
export function useEmptyChatFallback({
  tabsOpen,
  pickerOpen,
  chatCollapsed,
  workspacePending,
  loadingConversation,
  openAgentPanel,
}: {
  tabsOpen: boolean;
  pickerOpen: boolean;
  chatCollapsed: boolean;
  workspacePending: boolean;
  loadingConversation: boolean;
  openAgentPanel: () => void;
}) {
  useEffect(() => {
    if (
      !tabsOpen &&
      !pickerOpen &&
      chatCollapsed &&
      !workspacePending &&
      !loadingConversation
    )
      openAgentPanel();
  }, [
    chatCollapsed,
    loadingConversation,
    openAgentPanel,
    pickerOpen,
    tabsOpen,
    workspacePending,
  ]);
}

interface WorkspaceLaunchLayout {
  chatCollapsed: boolean;
  workspaceStartsOpen: boolean;
  workspaceDefaultSize: string;
}

/** The split the workbench mounts with. Loading or reloading a project
 *  opens its workspace across the full pane with the chat closed: a
 *  workspace launch, a Library or page link, or the restored tabs. Only a
 *  load with nothing to show (a new chat) mounts chat only. The person opens
 *  the chat themself. The agent switching branch also remounts the workbench,
 *  which is not a load: a chat that was open then stays open. */
function workspaceLaunchLayout({
  workspaceLaunch,
  collapseAgentOnLaunch,
  libraryRequested,
  pageRequested,
  restoredTabs,
  chatLeftOpen,
}: {
  workspaceLaunch: boolean;
  collapseAgentOnLaunch: boolean;
  libraryRequested: boolean;
  pageRequested: boolean;
  restoredTabs: boolean;
  chatLeftOpen: boolean;
}): WorkspaceLaunchLayout {
  const chatCollapsed =
    workspaceLaunch ||
    collapseAgentOnLaunch ||
    (!chatLeftOpen && (libraryRequested || pageRequested || restoredTabs));
  return {
    chatCollapsed,
    workspaceStartsOpen: chatCollapsed,
    workspaceDefaultSize: chatCollapsed ? "100%" : "0%",
  };
}

/** Holds the launch layout from the render the workbench is restored in.
 *  Until then (``restoredTabs`` is ``null``) nothing is decided: the panels
 *  are not mounted, because their sizes depend on what the conversation
 *  restores. Deciding it later would mount a default and correct it on
 *  screen. */
export function useWorkspaceLaunchLayout({
  urlWorkspaceKind,
  urlWorkspaceId,
  collapseAgentOnLaunch,
  libraryRequested,
  pageRequested = false,
  restoredTabs,
  chatLeftOpen = false,
}: {
  urlWorkspaceKind: string | null;
  urlWorkspaceId: string | null;
  collapseAgentOnLaunch: boolean;
  libraryRequested: boolean;
  pageRequested?: boolean;
  restoredTabs: boolean | null;
  chatLeftOpen?: boolean;
}) {
  const workspaceLaunch = Boolean(urlWorkspaceKind && urlWorkspaceId);
  const directWorkspaceLaunchRef = useRef(
    workspaceLaunch || collapseAgentOnLaunch,
  );
  const [launch, setLaunch] = useState<WorkspaceLaunchLayout | null>(null);
  // The person's own open/close, once they make one.
  const [chatToggle, setChatCollapsed] = useState<boolean | null>(null);
  if (launch === null && restoredTabs !== null) {
    // Adjusting state while rendering: React re-renders before committing,
    // so the panels first mount with this layout.
    setLaunch(
      workspaceLaunchLayout({
        workspaceLaunch,
        collapseAgentOnLaunch,
        libraryRequested,
        pageRequested,
        restoredTabs,
        chatLeftOpen,
      }),
    );
  }
  useEffect(() => {
    if (workspaceLaunch || collapseAgentOnLaunch)
      directWorkspaceLaunchRef.current = true;
  }, [collapseAgentOnLaunch, workspaceLaunch]);
  return {
    ready: launch !== null,
    chatCollapsed: chatToggle ?? launch?.chatCollapsed ?? false,
    setChatCollapsed,
    workspaceStartsOpen: launch?.workspaceStartsOpen ?? false,
    workspaceDefaultSize: launch?.workspaceDefaultSize ?? "0%",
    directWorkspaceLaunchRef,
  };
}

export function useWorkspaceOpening({
  launchKey,
  requested,
  ready,
  failed,
}: {
  launchKey: string;
  requested: boolean;
  ready: boolean;
  failed: boolean;
}): boolean {
  const [opened, setOpened] = useState<string | null>(null);
  useEffect(() => {
    if (ready) setOpened(launchKey);
  }, [launchKey, ready]);
  return requested && opened !== launchKey && !failed;
}
