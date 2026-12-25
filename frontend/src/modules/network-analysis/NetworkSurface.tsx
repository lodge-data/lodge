/**
 * Controlled network-analysis surface.
 *
 * Always renders a multi-pane grid — even for a single pane. That
 * keeps the pane component stable across 1↔N transitions so pane
 * filter state survives an ``add_pane`` from the agent. When there
 * is one pane the grid collapses to a single full-width cell with
 * no "Comparing N graphs" chrome.
 *
 * Consumes an external state owner (``graphs`` + handlers) so the
 * same surface powers both the URL-backed ``/network`` route and the
 * chat morphing workspace panel. The optional ``headerLeading`` slot
 * lets the workspace embed identity (workspace name + Publish button)
 * without forking the rendering.
 */

import { IconPlus } from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type MutableRefObject,
} from "react";
import { Button } from "@/components/ui/button";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import type { NetworkSourceSelection } from "./DatasetSwitcher";
import { MAX_GRAPHS, paneIdentityKey } from "./graphsUrl";
import { applyViewModeCommand } from "./networkViewModeCommand";
import { NetworkGraphPane } from "./NetworkGraphPane";
import { networkGridClass, networkGridItemClass } from "./networkSurfaceLayout";
import type { NetworkPaneHandle } from "./paneHandle";
import { usePortalPresence } from "./usePortalPresence";
import { useI18n } from "@/lib/i18n";

const NetworkLogo = ASSET_KIND_LOGOS.network_workspace;

interface NetworkSurfaceProps {
  graphs: NetworkSourceSelection[];
  onSourceChangeAt: (index: number, next: NetworkSourceSelection) => void;
  onCloseAt: (index: number) => void;
  onAddGraph: () => void;
  /** Extra content placed to the left of the default header row
   *  (workspace name badge, Publish button, etc.). Rendered in every
   *  layout branch so the surrounding chrome stays consistent. */
  headerLeading?: React.ReactNode;
  /** When true, the ontology empty-state CTAs link back to the
   *  research agent. In the chat-embedded version the CTAs would
   *  point the user at the chat they're already in, so hide them. */
  showEmptyStateCtas?: boolean;
  /** Callback the surface invokes whenever a pane publishes (or
   *  nulls out) its imperative handle. The chat workspace uses this
   *  to address individual panes by index for agent commands + state
   *  aggregation. Not used by the URL-backed /network route. */
  onPaneHandle?: (index: number, handle: NetworkPaneHandle | null) => void;
  /** Controlled active-pane index. When provided, MultiGraphGrid
   *  uses this value and calls ``onActivePaneChange`` on user click
   *  instead of managing its own state — so an agent command that
   *  writes the index also updates the filter sidebar + highlight.
   *  When omitted, the grid manages its own state (URL-backed
   *  /network route). */
  activePaneIndex?: number;
  /** Called when the user clicks into a pane in the multi-grid
   *  layout, OR when the grid wants to initialise the controlled
   *  index. Surfaces the active index to the workspace so contextRef
   *  can report it. */
  onActivePaneChange?: (index: number) => void;
  initialPaneStates?: (Record<string, unknown> | null)[];
  /** Imperative surface-level commands that are not owned by a
   *  single pane, currently the compact controls surface. */
  surfaceCommandRef?: MutableRefObject<
    ((cmd: Record<string, unknown>) => void) | null
  >;
}

export function NetworkSurface({
  graphs,
  onSourceChangeAt,
  onCloseAt,
  onAddGraph,
  headerLeading,
  showEmptyStateCtas = true,
  onPaneHandle,
  activePaneIndex,
  onActivePaneChange,
  initialPaneStates,
  surfaceCommandRef,
}: NetworkSurfaceProps) {
  // Always route through MultiGraphGrid — even single-pane. Keeping
  // the same pane component mounted across 1↔N transitions preserves
  // per-pane filters and selection while the shared inspector carries
  // the active selection.
  void showEmptyStateCtas;
  return (
    <MultiGraphGrid
      graphs={graphs}
      onSourceChangeAt={onSourceChangeAt}
      onCloseAt={onCloseAt}
      onAddGraph={onAddGraph}
      headerLeading={headerLeading}
      onPaneHandle={onPaneHandle}
      activePaneIndex={activePaneIndex}
      onActivePaneChange={onActivePaneChange}
      initialPaneStates={initialPaneStates}
      surfaceCommandRef={surfaceCommandRef}
    />
  );
}

/** Multi-graph grid layout.
 *
 * Pane controls live in each pane's compact header. The only shared panel is
 * the inspector, and it occupies width only while the active pane has a real
 * selection.
 *
 * Each pane is keyed by its encoded source so that swapping one pane's
 * source doesn't remount neighbors, and deleting a pane preserves the
 * identity of the ones that remain.
 */
function MultiGraphGrid({
  graphs,
  onSourceChangeAt,
  onCloseAt,
  onAddGraph,
  headerLeading,
  onPaneHandle,
  activePaneIndex,
  onActivePaneChange,
  initialPaneStates,
  surfaceCommandRef,
}: {
  graphs: NetworkSourceSelection[];
  onSourceChangeAt: (index: number, next: NetworkSourceSelection) => void;
  onCloseAt: (index: number) => void;
  onAddGraph: () => void;
  headerLeading?: React.ReactNode;
  onPaneHandle?: (index: number, handle: NetworkPaneHandle | null) => void;
  activePaneIndex?: number;
  onActivePaneChange?: (index: number) => void;
  initialPaneStates?: (Record<string, unknown> | null)[];
  surfaceCommandRef?: MutableRefObject<
    ((cmd: Record<string, unknown>) => void) | null
  >;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // Controlled-or-uncontrolled. When ``activePaneIndex`` is provided
  // the grid follows it (so ``set_active_pane`` agent commands
  // actually update the visual active pane + controls). Falls
  // back to local state for the URL-backed /network route that
  // doesn't plumb an external owner.
  const [uncontrolledIndex, setUncontrolledIndex] = useState(0);
  const activeIndex = activePaneIndex ?? uncontrolledIndex;
  const setActiveIndex = useCallback(
    (index: number) => {
      if (activePaneIndex === undefined) setUncontrolledIndex(index);
      onActivePaneChange?.(index);
    },
    [activePaneIndex, onActivePaneChange],
  );
  // Clamp during render instead of in an effect: if a pane was
  // removed the stored index can exceed the new bounds; derive the
  // live value each render and leave the stored state alone.
  const effectiveActiveIndex = Math.min(activeIndex, graphs.length - 1);
  const [detailSlot, setDetailSlot] = useState<HTMLDivElement | null>(null);
  const detailPresent = usePortalPresence(detailSlot);
  const [controlsPaneIndex, setControlsPaneIndex] = useState<number | null>(
    null,
  );

  useEffect(() => {
    if (!surfaceCommandRef) return;
    surfaceCommandRef.current = (cmd: Record<string, unknown>) => {
      if (typeof cmd.show_filters_panel === "boolean") {
        setControlsPaneIndex(
          cmd.show_filters_panel ? effectiveActiveIndex : null,
        );
      }
      applyViewModeCommand(
        cmd,
        graphs,
        effectiveActiveIndex,
        onSourceChangeAt,
        i18nT,
      );
    };
    return () => {
      surfaceCommandRef.current = null;
    };
  }, [surfaceCommandRef, graphs, effectiveActiveIndex, onSourceChangeAt, i18nT]);

  // 1 pane → full-width single cell. 2 → side-by-side. 3 → one
  // large context pane plus two stacked comparison panes. 4 → 2×2.
  const layoutClass = networkGridClass(graphs.length);

  // Collision-resistant keys: encoded source suffixed with a
  // "first-seen" index so two identical sources get distinct keys.
  // Built from the pane's source IDENTITY, view mode excluded —
  // toggling a pane onto the map must not remount it and drop the
  // filters the user set up in the relational view.
  const keys = useMemo(() => {
    const seen = new Map<string, number>();
    return graphs.map((g) => {
      const base = paneIdentityKey(g);
      const n = (seen.get(base) ?? 0) + 1;
      seen.set(base, n);
      return n === 1 ? base : `${base}#${n}`;
    });
  }, [graphs]);

  const paneHandlers = useMemo(
    () =>
      graphs.map((_, index) => ({
        onSourceChange: (next: NetworkSourceSelection) =>
          onSourceChangeAt(index, next),
        // Close button only shows when there's more than one pane —
        // otherwise there's nothing to close to and the X would just
        // be inert.
        onClose: graphs.length > 1 ? () => onCloseAt(index) : undefined,
        onActivate: () => setActiveIndex(index),
      })),
    [graphs, onSourceChangeAt, onCloseAt, setActiveIndex],
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 border-b px-2 py-1.5">
        {headerLeading ?? (
          <>
            <NetworkLogo className="h-5 w-5 text-muted-foreground" />
            <h1 className="text-lg font-semibold text-foreground">
              {i18nT("Network Analysis")}
            </h1>
          </>
        )}
        {graphs.length > 1 && (
          <span className="text-xs text-muted-foreground">
            {i18nRich("Comparing {value0} graphs", { value0: graphs.length })}
          </span>
        )}
        <div className="flex-1" />
        {graphs.length < MAX_GRAPHS && (
          <Button
            variant="outline"
            size="icon-xs"
            onClick={onAddGraph}
            aria-label={i18nT("Add comparison graph")}
            title={i18nT("Add graph")}
          >
            <IconPlus className="h-3 w-3" />
          </Button>
        )}
      </div>
      <div
        className="relative min-h-0 flex-1 overflow-hidden"
        style={
          {
            "--network-inspector-width": detailPresent
              ? "min(28rem, calc(100% - 3rem))"
              : "0px",
          } as React.CSSProperties
        }
      >
        <div className={`grid h-full min-h-0 gap-px bg-border ${layoutClass}`}>
          {graphs.map((graph, index) => {
            const isActive = index === effectiveActiveIndex;
            return (
              <div
                key={keys[index]}
                className={`relative min-h-0 bg-background ${networkGridItemClass(graphs.length, index)} ${
                  isActive ? "ring-1 ring-selection-border-strong ring-inset" : ""
                }`}
                onMouseDownCapture={paneHandlers[index].onActivate}
              >
                <NetworkGraphPane
                  source={graph}
                  onSourceChange={paneHandlers[index].onSourceChange}
                  onClose={paneHandlers[index].onClose}
                  detailSlot={detailSlot}
                  isActive={isActive}
                  controlsOpen={
                    isActive && controlsPaneIndex === effectiveActiveIndex
                  }
                  onControlsOpenChange={(open) =>
                    setControlsPaneIndex(open ? index : null)
                  }
                  initialState={initialPaneStates?.[index] ?? null}
                  handleRef={
                    onPaneHandle ? (h) => onPaneHandle(index, h) : undefined
                  }
                />
              </div>
            );
          })}
        </div>
        <aside
          aria-hidden={!detailPresent}
          className={`absolute inset-y-0 right-0 z-30 w-[min(28rem,calc(100%_-_3rem))] border-l border-border bg-background shadow-2xl transition-[transform,opacity] duration-200 ease-out ${
            detailPresent
              ? "translate-x-0 opacity-100"
              : "pointer-events-none translate-x-full opacity-0"
          }`}
        >
          <div ref={setDetailSlot} className="h-full" />
        </aside>
      </div>
    </div>
  );
}
