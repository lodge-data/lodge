import type { PageTabState } from "@/modules/library-tabs/WorkspaceTabSet";
import { Suspense, useEffect, type RefObject, type ReactNode } from "react";
import { Panel, type PanelImperativeHandle } from "react-resizable-panels";
import { toast } from "sonner";
import type {
  TabState,
  WorkspaceKind,
  WorkspaceType,
} from "@/hooks/useWorkspaceTabs";
import {
  NO_ACTIVE_WORK,
  useProjectActiveWork,
} from "@/hooks/useProjectActiveWork";
import {
  extractWorkspaceId,
  flagPanelAnimation,
  typeToKind,
} from "./ResearchViewModel";
import { handleWorkspaceUndoShortcut } from "./ResearchWorkspaceShortcuts";
import { openWorkspacePanel } from "./workspacePanelSizing";
import { LazyWorkspaceTabSet } from "@/modules/library-tabs/workbenchChunks";
import type { WorkspaceTabRefs } from "./WorkspacePanel";
import { useI18n } from "@/lib/i18n";
import type { I18nContextValue } from "@/lib/i18n";

interface ResearchWorkspacePaneProps {
  libraryRequested: boolean;
  fallbackToLibrary: boolean;
  openingWorkspace?: boolean;
  onPageState: (state: PageTabState) => void;
  panelRef: RefObject<PanelImperativeHandle | null>;
  groupRef: RefObject<HTMLDivElement | null>;
  tabsOpen: boolean;
  /** Reopen the pane when a drag collapses it. */
  keepOpen: boolean;
  /** Initial size paired with the chat panel's initial size. */
  defaultSize: string;
  tabs: TabState[];
  activeTabId: string | null;
  projectId: string | null;
  conversationId: string | null;
  pickerOpen: boolean;
  refsByTabId: Map<string, WorkspaceTabRefs>;
  pushSnapshot: (tabId: string, state: Record<string, unknown>) => void;
  goBack: (tabId: string) => void;
  canGoBack: (tabId: string) => boolean;
  headerLeading: ReactNode;
  setPickerOpen: (open: boolean) => void;
  setActiveTab: (tabId: string) => Promise<void>;
  closeTab: (tabId: string) => Promise<void>;
  reorder: (orderedTabIds: string[]) => Promise<void>;
  openWorkspaceTab: (
    kind: WorkspaceKind,
    workspaceId: string,
    setActive: boolean,
    initialData?: Record<string, unknown>,
    newTab?: boolean,
  ) => Promise<void>;
}

export function ResearchWorkspacePane({
  panelRef,
  defaultSize,
  libraryRequested,
  fallbackToLibrary,
  onPageState,
  openingWorkspace,
  groupRef,
  keepOpen,
  tabsOpen,
  tabs,
  activeTabId,
  projectId,
  conversationId,
  pickerOpen,
  refsByTabId,
  pushSnapshot,
  goBack,
  canGoBack,
  headerLeading,
  setPickerOpen,
  setActiveTab,
  closeTab,
  reorder,
  openWorkspaceTab,
}: ResearchWorkspacePaneProps) {
  const { t: i18nT } = useI18n();
  const activeWork = useProjectActiveWork(projectId);
  const shouldRenderWorkspacePanel =
    openingWorkspace ||
    tabsOpen ||
    pickerOpen ||
    Boolean(headerLeading) ||
    Boolean(conversationId);

  useEffect(() => {
    if (!activeTabId || pickerOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      handleWorkspaceUndoShortcut({
        event,
        activeTabId,
        pickerOpen,
        canGoBack,
        goBack,
      });
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeTabId, canGoBack, goBack, pickerOpen]);

  return (
    <Panel
      id="workspace"
      panelRef={panelRef}
      defaultSize={defaultSize}
      minSize="25%"
      collapsible
      collapsedSize="0%"
      // The library wraps panel content in an ``overflow: auto`` box, which
      // makes the tab strip and the tab body one scroll container, so a
      // ``scrollIntoView`` or focus from inside a tab could shift the tab
      // strip out of view with it. ``clip`` is not a scroll container;
      // tab bodies own their own scrolling.
      style={{ overflow: "clip" }}
      onResize={(size) => {
        if (size.asPercentage !== 0 || !keepOpen) return;
        // A drag past ``minSize`` collapses the pane while it still has
        // tabs. Re-open it once the library has finished the update that
        // collapsed it: a write made inside this callback is overwritten by
        // that update, and every later drag move collapses it again, so each
        // collapse gets its own deferred re-open rather than one guarded try.
        requestAnimationFrame(() => {
          const panel = panelRef.current;
          if (panel)
            openWorkspacePanel(panel, groupRef.current, flagPanelAnimation);
        });
      }}
    >
      {shouldRenderWorkspacePanel && (
        <Suspense fallback={null}>
          <LazyWorkspaceTabSet
            openingWorkspace={openingWorkspace}
            libraryRequested={libraryRequested}
            fallbackToLibrary={fallbackToLibrary}
            onPageState={onPageState}
            openWorkspace={(kind, id, data) =>
              openWorkspaceTab(kind, id, true, data)
            }
            tabs={tabs}
            activeWork={activeWork ?? NO_ACTIVE_WORK}
            activeTabId={activeTabId}
            projectId={projectId}
            conversationId={conversationId}
            onSelectTab={(tabId) => {
              void setActiveTab(tabId);
            }}
            onCloseTab={(tabId) => {
              void closeTab(tabId);
            }}
            onReorderTabs={(orderedTabIds) => {
              void reorder(orderedTabIds).catch((err: unknown) => {
                toast.error(
                  err instanceof Error
                    ? err.message
                    : i18nT("Failed to reorder tabs"),
                );
              });
            }}
            onRequestNewTab={() => setPickerOpen(true)}
            onLauncherOpen={(type, data) => {
              setPickerOpen(false);
              openLauncherTab({
                type,
                data,
                tabs,
                setActiveTab,
                openWorkspaceTab,
                translate: i18nT,
              });
            }}
            refsByTabId={refsByTabId}
            pushSnapshot={pushSnapshot}
            pickerOpen={pickerOpen}
            onClosePicker={() => setPickerOpen(false)}
            headerLeading={headerLeading}
          />
        </Suspense>
      )}
    </Panel>
  );
}

function openLauncherTab({
  type,
  data,
  tabs,
  setActiveTab,
  openWorkspaceTab,
  translate,
}: {
  type: WorkspaceType;
  data: Record<string, unknown>;
  tabs: TabState[];
  setActiveTab: (tabId: string) => Promise<void>;
  openWorkspaceTab: (
    kind: WorkspaceKind,
    workspaceId: string,
    setActive: boolean,
    initialData?: Record<string, unknown>,
    newTab?: boolean,
  ) => Promise<void>;
  translate: I18nContextValue["t"];
}) {
  if (!type) return;
  const kind = typeToKind(type);
  const workspaceId = extractWorkspaceId(type, data);
  if (!kind || !workspaceId) return;
  const existing = tabs.find(
    (tab) => tab.workspaceKind === kind && tab.workspaceId === workspaceId,
  );
  const action =
    existing && kind !== "model_studio" && kind !== "ontology"
      ? setActiveTab(existing.tabId)
      : openWorkspaceTab(
          kind,
          workspaceId,
          true,
          kind === "model_studio" ? data : undefined,
          kind === "ontology",
        );
  void action.catch((err: unknown) => {
    toast.error(
      err instanceof Error ? err.message : translate("Failed to open tab"),
    );
  });
}
