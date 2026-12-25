import type { AssetPageTab } from "@/modules/library-tabs/assetPageRoutes";
/**
 * Tab strip rendered at the top of the workspace pane.
 *
 * Chrome / VS Code style: every open tab shares one width so the strip
 * reads as a row rather than a ragged line of content-sized chips. Tabs
 * stretch to a comfortable maximum, shrink together as more open, and
 * stop at a floor that still fits a readable label — past that the strip
 * scrolls. The selected tab meets the workspace below. Short separators
 * divide adjacent inactive tabs. The trailing ``+`` opens the launcher.
 * Drag a tab to reorder;
 * the predicted drop position updates only during a deliberate drag.
 *
 * The cursor stays a normal pointer on hover — the drag affordance
 * is communicated through the browser's drag preview, not a stuck
 * "grab hand" on every tab the user happens to mouse over.
 */

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type KeyboardEvent,
} from "react";
import { IconActivity, IconPlus, IconX } from "@tabler/icons-react";

import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import {
  getWorkspaceLabel,
  getWorkspaceTabLabels,
} from "@/hooks/workspaceRegistry";
import type { TabState } from "@/hooks/useWorkspaceTabs";
import {
  activeWorkMatchesTab,
  type ActiveWorkEntry,
} from "@/hooks/useProjectActiveWork";
import { useWorkspaceManifest } from "@/modules/workspace/useManifest";
import { moveIdTo } from "@/lib/dragReorder";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { AnimatedWorkspaceTabs } from "./AnimatedWorkspaceTabs";
import { scrollLeftToReveal } from "./workspacePanelSizing";

interface WorkspaceTabStripProps {
  tabs: Array<TabState | AssetPageTab>;
  activeWork: ActiveWorkEntry[];
  activeTabId: string | null;
  pickerOpen?: boolean;
  onSelectTab: (tabId: string) => void;
  onCloseTab: (tabId: string) => void;
  onReorderTabs: (orderedTabIds: string[]) => void;
  onRequestNewTab: () => void;
  onClosePicker?: () => void;
}

// One shared sizing rule for every cell in the row — real tabs and the
// picker's placeholder alike — so the strip never mixes stretched and
// content-sized cells. The floor is the point where a label stops being
// readable; below it the strip scrolls instead of shrinking further.
export const TAB_SIZE = "min-w-[7.5rem] max-w-[220px] flex-1 basis-0";

function tabClassName(isActive: boolean, isDragging: boolean): string {
  return [
    "group relative flex items-center gap-1 rounded-t-lg",
    TAB_SIZE,
    "px-2.5 py-1 text-xs select-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
    isActive
      ? "bg-background font-medium text-foreground"
      : "text-muted-foreground hover:bg-surface-hover hover:text-foreground",
    isDragging ? "opacity-40 shadow-sm" : "transition-colors duration-150",
  ].join(" ");
}

/** The label, the hairline that divides two inactive cells, and the close
 *  button — shared so a styling decision is made once rather than once per
 *  cell kind. Drag wiring stays on the real tab's wrapper. */
function TabContent({
  label,
  title,
  separated,
  closeTooltip,
  closeLabel,
  closeAlways,
  onClose,
}: {
  label: string;
  title?: string;
  separated: boolean;
  closeTooltip: string;
  closeLabel: string;
  closeAlways: boolean;
  onClose: () => void;
}) {
  return (
    <>
      <span className="min-w-0 flex-1 truncate" title={title}>
        {label}
      </span>
      {separated && (
        <span
          aria-hidden
          className="pointer-events-none absolute right-0 top-1/2 h-3.5 w-px -translate-y-1/2 bg-border transition-opacity group-hover:opacity-0"
        />
      )}
      <ShellTooltip label={closeTooltip}>
        <button
          type="button"
          draggable={false}
          onClick={(event) => {
            // Stop the click from bubbling to the tab body, which would
            // also fire onSelectTab and try to activate the tab we're
            // about to close.
            event.stopPropagation();
            onClose();
          }}
          onMouseDown={(event) => {
            // Prevent the tab's drag from initiating when the user is
            // going for the close button — without this a quick click
            // feels like a near-miss drag.
            event.stopPropagation();
          }}
          className={[
            "shrink-0 rounded p-0.5 text-muted-foreground/70 transition-opacity",
            "hover:bg-surface-hover hover:text-foreground focus-visible:opacity-100",
            closeAlways ? "opacity-100" : "opacity-0 group-hover:opacity-100",
          ].join(" ")}
          aria-label={closeLabel}
        >
          <IconX size={12} />
        </button>
      </ShellTooltip>
    </>
  );
}

export function WorkspaceTabStrip({
  tabs,
  activeWork,
  activeTabId,
  pickerOpen = false,
  onSelectTab,
  onCloseTab,
  onReorderTabs,
  onRequestNewTab,
  onClosePicker,
}: WorkspaceTabStripProps) {
  const { t: i18nT } = useI18n();
  const [drag, setDrag] = useState<{
    tabId: string;
    startX: number;
    width: number;
  } | null>(null);
  const [targetIndex, setTargetIndex] = useState(0);

  const tabIds = useMemo(() => tabs.map((tab) => tab.tabId), [tabs]);

  // Kind labels come from the workspace manifest (keyed by kind, the
  // same source the gallery and hub read) so a new workspace kind is
  // labelled without a frontend edit. The static type registry is the
  // fallback for the brief window before the manifest lands.
  const { workspaces: workspaceManifest } = useWorkspaceManifest();
  const kindLabels = useMemo(() => {
    const byKind = new Map<string, string>();
    for (const entry of workspaceManifest ?? []) {
      byKind.set(entry.workspace_kind, entry.display_name);
    }
    return byKind;
  }, [workspaceManifest]);

  const sourceIndex = drag ? tabIds.indexOf(drag.tabId) : -1;

  // Selection and content updates never apply positional transforms to tabs.
  const tabRefs = useRef<Map<string, HTMLDivElement>>(new Map());

  const setTabRef = (tabId: string) => (el: HTMLDivElement | null) => {
    if (el) tabRefs.current.set(tabId, el);
    else tabRefs.current.delete(tabId);
  };

  // The picker's placeholder stands in for the active tab while it is
  // open, so no real tab is active then.
  const activeIndex = pickerOpen
    ? -1
    : tabs.findIndex((tab) => tab.tabId === activeTabId);

  // Keep the selected tab in view: after switching tabs, when the strip
  // narrows past its cells, and when it widens again. Written to the strip's
  // own ``scrollLeft`` rather than through ``scrollIntoView``, which would
  // also scroll every ancestor of the strip.
  const stripRef = useRef<HTMLDivElement | null>(null);
  const placeholderRef = useRef<HTMLDivElement | null>(null);
  const revealTabId = pickerOpen ? null : activeTabId;
  const revealActiveTab = useRef(() => {});
  revealActiveTab.current = () => {
    const strip = stripRef.current;
    const target = revealTabId
      ? tabRefs.current.get(revealTabId)
      : placeholderRef.current;
    if (!strip || !target) return;
    const next = scrollLeftToReveal(strip, target);
    if (Math.abs(next - strip.scrollLeft) >= 1) strip.scrollLeft = next;
  };
  const tabOrderKey = tabIds.join("|");
  useEffect(() => {
    revealActiveTab.current();
  }, [revealTabId, pickerOpen, tabOrderKey]);
  useEffect(() => {
    const strip = stripRef.current;
    if (!strip || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => revealActiveTab.current());
    observer.observe(strip);
    return () => observer.disconnect();
  }, []);

  // Equal-width tabs exchange slots after half a cell of travel, wherever
  // the tab was grabbed. Include scrolling during the drag in that travel.
  const slotAt = (event: DragEvent<HTMLDivElement>) => {
    if (!drag || !drag.width) return sourceIndex;
    const distance =
      event.clientX + event.currentTarget.scrollLeft - drag.startX;
    const slots = Math.round(Math.abs(distance) / drag.width);
    return Math.max(
      0,
      Math.min(tabs.length - 1, sourceIndex + Math.sign(distance) * slots),
    );
  };

  return (
    <div
      ref={stripRef}
      className="scrollbar-none relative flex min-w-0 flex-1 items-stretch overflow-x-auto overflow-y-hidden pt-1"
      onDragOver={(event) => {
        if (sourceIndex < 0) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        setTargetIndex(slotAt(event));
      }}
      onDrop={(event) => {
        if (!drag || sourceIndex < 0) return;
        event.preventDefault();
        const destination = slotAt(event);
        setDrag(null);
        if (destination !== sourceIndex) {
          onReorderTabs(
            moveIdTo(
              tabIds,
              drag.tabId,
              tabIds[destination],
              destination > sourceIndex ? "after" : "before",
            ),
          );
        }
      }}
      role="tablist"
      aria-label={i18nT("Workspace tabs")}
    >
      <AnimatedWorkspaceTabs onSettled={() => revealActiveTab.current()}>
        {tabs.map((tab, index) => {
          const isActive = index === activeIndex;
          const isDragging = drag?.tabId === tab.tabId;
          // Move the cells visually; keep the native drag source mounted in place.
          let offset = 0;
          if (sourceIndex >= 0) {
            if (isDragging) offset = targetIndex - index;
            else if (sourceIndex < index && index <= targetIndex) offset = -1;
            else if (targetIndex <= index && index < sourceIndex) offset = 1;
          }
          // A separator divides two inactive tabs. The raised active tab
          // provides its own edge, and the last tab needs no rule before
          // the empty rail, so both suppress it.
          const separated =
            index + 1 < tabs.length &&
            index !== activeIndex &&
            index + 1 !== activeIndex;
          const hasActiveWork =
            !("href" in tab) &&
            activeWork.some((item) =>
              activeWorkMatchesTab(item, tab.workspaceKind, tab.workspaceId),
            );
          // The workspace's own name is what the user recognises; the
          // kind label is useless once two tabs share it, so it moves to
          // the hover title.
          const { label, title } =
            "href" in tab
              ? { label: tab.label, title: tab.label }
              : getWorkspaceTabLabels(
                  kindLabels.get(tab.workspaceKind) ??
                    i18nT(getWorkspaceLabel(tab.workspaceType)),
                  tab.workspaceName,
                );
          const activateTab = () => {
            if (pickerOpen) onClosePicker?.();
            if (!isActive) onSelectTab(tab.tabId);
          };
          const accessibleLabel = hasActiveWork
            ? `${i18nT(label)}, ${i18nT("active work")}`
            : i18nT(label);
          return (
            <div
              ref={setTabRef(tab.tabId)}
              key={tab.tabId}
              role="tab"
              aria-selected={isActive}
              aria-label={accessibleLabel}
              title={
                hasActiveWork
                  ? `${i18nT(title)} · ${i18nT("Active work")}`
                  : i18nT(title)
              }
              tabIndex={0}
              draggable
              className={`${tabClassName(isActive, isDragging)} cursor-pointer`}
              onClick={activateTab}
              onKeyDown={(event: KeyboardEvent<HTMLDivElement>) => {
                if (event.key !== "Enter" && event.key !== " ") return;
                event.preventDefault();
                activateTab();
              }}
              onDragStart={(event) => {
                setDrag({
                  tabId: tab.tabId,
                  width: event.currentTarget.getBoundingClientRect().width,
                  startX: event.clientX + (stripRef.current?.scrollLeft ?? 0),
                });
                setTargetIndex(index);
                event.dataTransfer.effectAllowed = "move";
                event.dataTransfer.setData("text/plain", tab.tabId);
              }}
              onDragEnd={() => setDrag(null)}
              data-tab-reordering={drag ? "" : undefined}
              style={
                offset
                  ? { transform: `translateX(${offset * 100}%)` }
                  : undefined
              }
            >
              {hasActiveWork && (
                <IconActivity size={14} aria-hidden className="shrink-0" />
              )}
              <TabContent
                label={i18nT(label)}
                title={i18nT(title)}
                separated={separated}
                closeTooltip={defineSourceText("Close tab")}
                closeLabel={i18nT("Close {value0} tab", {
                  value0: i18nT(label),
                })}
                closeAlways={isActive}
                onClose={() => onCloseTab(tab.tabId)}
              />
            </div>
          );
        })}
        {pickerOpen && (
          <div
            key="workspace-new-tab-picker"
            ref={placeholderRef}
            role="tab"
            aria-selected
            className={tabClassName(true, false)}
          >
            <TabContent
              label={i18nT("New tab")}
              separated={false}
              closeTooltip={defineSourceText("Close new tab picker")}
              closeLabel={i18nT("Close new tab picker")}
              closeAlways
              onClose={() => onClosePicker?.()}
            />
          </div>
        )}
      </AnimatedWorkspaceTabs>
      <ShellTooltip label={defineSourceText("New tab")}>
        <button
          type="button"
          onClick={() => {
            if (!pickerOpen) onRequestNewTab();
          }}
          className="flex shrink-0 items-center justify-center px-2 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
          aria-label={i18nT("Open a new workspace tab")}
        >
          <IconPlus size={14} />
        </button>
      </ShellTooltip>
    </div>
  );
}
