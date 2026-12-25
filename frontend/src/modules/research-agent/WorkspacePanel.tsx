import { SurfaceActivityContext } from "@/components/ui/surface-activity";
import type { AssetPageTab } from "@/modules/library-tabs/assetPageRoutes";
/**
 * Multi-tab workspace pane.
 *
 * Renders the tab strip at the top, then mounts every open tab
 * simultaneously with ``visibility: hidden`` + ``position: absolute``
 * on inactive ones. Mounting all tabs preserves expensive imperative
 * state (network canvases and Univer workbooks in spreadsheets)
 * across switches —
 * remounting on every tab click would tear those down and cause
 * visible re-layout.
 *
 * Each tab carries its own command/context/refresh refs so per-kind
 * agent control tools can dispatch into the active tab's renderer
 * without leaking refs across siblings.
 */

import {
  memo,
  useEffect,
  useMemo,
  useState,
  type MutableRefObject,
  type ReactNode,
} from "react";
import { IconX } from "@tabler/icons-react";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import { getWorkspaceOpenPath } from "@/hooks/workspaceOpenPath";
import type { TabState, WorkspaceType } from "@/hooks/useWorkspaceTabs";
import type { ActiveWorkEntry } from "@/hooks/useProjectActiveWork";
import type { WorkspaceCommandHandler } from "./workspaceCommandTypes";
import { WorkspaceRenderer } from "./standaloneWorkspaceRenderers";
import { WorkspaceLauncher } from "./WorkspaceLauncher";
import { WorkspaceFullscreen } from "./WorkspaceFullscreen";
import { WorkspaceTabStrip } from "./WorkspaceTabStrip";
import { useI18n } from "@/lib/i18n";

// A tab switch re-renders this panel, but only the two tabs whose
// visibility flips need anything new; their wrapper ``div`` carries
// that. The renderer itself gets the same props it had (stable per-tab
// refs, the memoized ``pushSnapshot`` wrapper, the tab's own data), so
// memoizing it keeps every other open workspace -- Univer workbooks,
// network canvases -- from re-rendering on each click.
const TabWorkspaceRenderer = memo(WorkspaceRenderer);

export interface WorkspaceTabRefs {
  commandRef: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef: MutableRefObject<(() => Record<string, unknown>) | null>;
  refreshRef: MutableRefObject<(() => void) | null>;
}

export interface WorkspacePanelProps {
  openingWorkspace?: boolean;
  openingContent?: ReactNode;
  pageTabs?: AssetPageTab[];
  activePageId?: string | null;
  tabOrder?: string[];
  renderPage?: (page: AssetPageTab) => ReactNode;
  onOpenLibrary?: () => void;
  tabs: TabState[];
  activeWork: ActiveWorkEntry[];
  activeTabId: string | null;
  /** Project to scope the launcher's list/create calls when no
   *  tabs are open. Existing renderers derive project context from
   *  their own data. */
  projectId: string | null;
  conversationId?: string | null;
  /** ``onSelectTab`` is the click-to-activate handler driving the
   *  tab strip. ``onCloseTab`` and ``onRequestNewTab`` are passthroughs
   *  to the strip's affordances. */
  onSelectTab: (tabId: string) => void;
  onCloseTab: (tabId: string) => void;
  onReorderTabs: (orderedTabIds: string[]) => void;
  onRequestNewTab: () => void;
  /** Handler the empty-state launcher calls when the user picks a
   *  workspace. Accepts the launcher's wide ``WorkspaceType`` (which
   *  includes ``null`` for "no selection"); the upstream wiring drops
   *  null calls and translates valid types into ``openTab`` requests. */
  onLauncherOpen: (type: WorkspaceType, data: Record<string, unknown>) => void;
  /** Per-tab refs. The active tab's bundle is what the chat-side
   *  agent dispatch wires into; each renderer mounts with its own
   *  refs so tool calls can target the right pane. Lookup by
   *  ``tabId``; a missing entry means the caller didn't pre-allocate
   *  refs for that tab — the renderer still mounts but command-side
   *  integrations no-op. */
  refsByTabId: Map<string, WorkspaceTabRefs>;
  /** Per-tab snapshot push. Renderers emit snapshots into the active
   *  tab's history via ``pushSnapshot(tabId, data)``. */
  pushSnapshot: (tabId: string, data: Record<string, unknown>) => void;
  /** When ``true`` while at least one tab is open, the launcher
   *  renders as a transient selected "New tab" so existing tabs remain
   *  reachable from the strip. Set by clicking the ``+`` in the tab
   *  strip; cleared by ``onLauncherOpen`` selection or the picker tab's
   *  close button. */
  pickerOpen: boolean;
  /** Dismiss the transient picker tab without picking. */
  onClosePicker: () => void;
  headerLeading?: ReactNode;
}

export function WorkspacePanel({
  tabs,
  activeWork,
  activeTabId,
  projectId,
  conversationId,
  onSelectTab,
  onCloseTab,
  onReorderTabs,
  onRequestNewTab,
  onLauncherOpen,
  refsByTabId,
  pushSnapshot,
  pickerOpen,
  onClosePicker,
  headerLeading,
  pageTabs = [],
  activePageId = null,
  tabOrder = [],
  renderPage,
  onOpenLibrary,
  openingWorkspace,
  openingContent,
}: WorkspacePanelProps) {
  const { t: i18nT } = useI18n();
  const [visitedPages, setVisitedPages] = useState<Set<string>>(
    () => new Set(),
  );
  useEffect(() => {
    if (activePageId)
      setVisitedPages((previous) =>
        previous.has(activePageId)
          ? previous
          : new Set(previous).add(activePageId),
      );
  }, [activePageId]);
  const empty = tabs.length === 0 && pageTabs.length === 0;
  const displayTabs = [...tabs, ...pageTabs].sort(
    (a, b) => tabOrder.indexOf(a.tabId) - tabOrder.indexOf(b.tabId),
  );
  const showPickerTab = pickerOpen && !empty;

  // Esc dismisses the picker tab so the user isn't trapped after
  // clicking ``+`` by accident — matches dialog conventions.
  useEffect(() => {
    if (!showPickerTab) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClosePicker();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [showPickerTab, onClosePicker]);

  // Stable per-tab ``pushSnapshot`` wrappers. The renderer signature
  // takes a ``(data) => void`` (no tabId), so each tab needs a
  // closure that bakes in its own tabId. Workspace components like
  // ``QualitativeWorkspace`` / ``DataAnalysisWorkspace`` /
  // ``SpreadsheetWorkspace`` put ``pushSnapshot`` in a useEffect dep
  // array and call it inside — passing a fresh inline wrapper on
  // every render makes those effects re-fire every render, which
  // re-fires ``setTabs`` upstream, which re-renders this component
  // with another fresh wrapper… that's React error #185 ("Maximum
  // update depth exceeded").
  //
  // Memoizing on a string-derived key means the wrapper map only
  // recomputes when the SET of tabIds changes (open/close), not when
  // any individual tab's data updates. Since ``pushSnapshot`` from
  // the hook is itself a stable ``useCallback(.., [])``, the closures
  // we build below stay stable for each tab's lifetime.
  const tabIdsKey = tabs.map((t) => t.tabId).join("|");
  const pushByTab = useMemo(() => {
    const map = new Map<string, (data: Record<string, unknown>) => void>();
    for (const tab of tabs) {
      const tabId = tab.tabId;
      map.set(tabId, (data) => pushSnapshot(tabId, data));
    }
    return map;
    // ``tabs`` is read-via-tabIdsKey: a string join of tabIds. Using
    // ``tabs`` directly would invalidate the memo on every snapshot
    // push (new array reference); the join key only changes when the
    // set of open tabs changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabIdsKey, pushSnapshot]);

  const selectedTab = displayTabs.find(
    (tab) => tab.tabId === (activePageId ?? activeTabId),
  );
  const bookmark =
    projectId && selectedTab && !pickerOpen && !openingWorkspace
      ? "href" in selectedTab
        ? selectedTab.href
        : getWorkspaceOpenPath(
            selectedTab.workspaceKind,
            projectId,
            selectedTab.workspaceId,
          )
      : null;

  return (
    <WorkspaceFullscreen
      chrome={
        !empty && (
          <div className="flex min-w-0 flex-1 items-stretch overflow-clip">
            {headerLeading && (
              <div
                data-workspace-reveal-shell
                className="flex items-center px-1.5 py-1"
              >
                {headerLeading}
              </div>
            )}
            <WorkspaceTabStrip
              tabs={displayTabs}
              activeWork={activeWork}
              activeTabId={activePageId ?? activeTabId}
              pickerOpen={showPickerTab}
              onSelectTab={onSelectTab}
              onCloseTab={onCloseTab}
              onReorderTabs={onReorderTabs}
              onRequestNewTab={onRequestNewTab}
              onClosePicker={onClosePicker}
            />
          </div>
        )
      }
    >
      <div className="relative min-h-0 flex-1 overflow-clip">
        {bookmark && (
          <meta name="lodge-workspace-location" content={bookmark} />
        )}
        {openingWorkspace && (
          <div
            className="absolute inset-0 z-10 flex items-center justify-center bg-background text-sm text-muted-foreground"
            role={openingContent ? undefined : "status"}
          >
            {openingContent ?? i18nT("Opening workspace…")}
          </div>
        )}
        {empty && !openingWorkspace ? (
          // No tabs — show the launcher full-pane. headerLeading
          // (e.g. show-chat toggle) belongs here too so the user can
          // recover the chat panel even from the empty state.
          <div className="flex h-full min-h-0 flex-col">
            {(headerLeading || pickerOpen) && (
              <div className="flex items-center justify-end gap-1 border-b border-border px-2 py-1">
                <span data-workspace-reveal-shell>{headerLeading}</span>
                {pickerOpen && (
                  <button
                    type="button"
                    onClick={onClosePicker}
                    className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
                    title={i18nT("Close (Esc)")}
                    aria-label={i18nT("Close workspace picker")}
                  >
                    <IconX size={14} />
                  </button>
                )}
              </div>
            )}
            {/* ``min-h-0`` overrides the flex-child default
                ``min-height: auto`` so the launcher's inner
                ``overflow-y-auto`` engages instead of the pane growing
                to fit every section and clipping past the bottom. */}
            <div className="min-h-0 flex-1">
              <ErrorBoundary>
                <WorkspaceLauncher
                  projectId={projectId}
                  onOpen={onLauncherOpen}
                  onOpenLibrary={onOpenLibrary}
                />
              </ErrorBoundary>
            </div>
          </div>
        ) : (
          tabs.map((tab) => {
            const isActive =
              !openingWorkspace &&
              !showPickerTab &&
              !activePageId &&
              tab.tabId === activeTabId;
            const refs = refsByTabId.get(tab.tabId);
            return (
              <div
                key={tab.tabId}
                role="tabpanel"
                aria-hidden={!isActive}
                inert={!isActive}
                // ``visibility: hidden`` + ``position: absolute`` keeps
                // imperative DOM state alive (network canvases, Univer)
                // but removes the inactive tab from layout flow so the
                // active one occupies the full pane.
                style={
                  isActive
                    ? {
                        position: "relative",
                        inset: 0,
                        height: "100%",
                        zIndex: 1,
                      }
                    : {
                        position: "absolute",
                        inset: 0,
                        opacity: 0,
                        pointerEvents: "none",
                        zIndex: 0,
                      }
                }
              >
                <SurfaceActivityContext.Provider value={isActive}>
                  <ErrorBoundary>
                    <TabWorkspaceRenderer
                      type={tab.workspaceType}
                      workspaceData={tab.workspaceData}
                      commandRef={refs?.commandRef}
                      contextRef={refs?.contextRef}
                      refreshRef={refs?.refreshRef}
                      pushSnapshot={pushByTab.get(tab.tabId)}
                      conversationId={conversationId}
                      activeWork={activeWork}
                    />
                  </ErrorBoundary>
                </SurfaceActivityContext.Provider>
              </div>
            );
          })
        )}

        {pageTabs.map((page) => (
          <div
            key={page.tabId}
            role="tabpanel"
            hidden={
              openingWorkspace || showPickerTab || activePageId !== page.tabId
            }
            inert={
              openingWorkspace || showPickerTab || activePageId !== page.tabId
            }
            className="h-full min-h-0 min-w-0 overflow-auto"
          >
            <SurfaceActivityContext.Provider
              value={
                !openingWorkspace &&
                !showPickerTab &&
                activePageId === page.tabId
              }
            >
              <ErrorBoundary>
                {activePageId === page.tabId || visitedPages.has(page.tabId)
                  ? renderPage?.(page)
                  : null}
              </ErrorBoundary>
            </SurfaceActivityContext.Provider>
          </div>
        ))}
        {showPickerTab && (
          <div
            role="tabpanel"
            className="absolute inset-0 flex flex-col bg-background"
          >
            <div className="min-h-0 flex-1 overflow-hidden">
              <ErrorBoundary>
                <WorkspaceLauncher
                  projectId={projectId}
                  onOpen={onLauncherOpen}
                  onOpenLibrary={onOpenLibrary}
                />
              </ErrorBoundary>
            </div>
          </div>
        )}
      </div>
    </WorkspaceFullscreen>
  );
}
