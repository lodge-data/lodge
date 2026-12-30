import { IconRefresh, IconX } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import type { NetworkRenderStats } from "./BinaryGpuNetworkCanvas";
import type { NetworkData } from "./useNetworkData";
import type { PickMode } from "./compact-ontology-pane-types";
import { useI18n, getActiveLocale } from "@/lib/i18n";

interface CompactOntologyStatusOverlaysProps {
  geographic: boolean;
  /** Only what a reader should know is wrong: no counts, no healthy state. */
  problemsOnly?: boolean;
  pickMode: PickMode;
  error: string | null;
  graphNodeCount: number;
  graphEdgeCount: number;
  meta: NetworkData["meta"];
  graphWindow: NonNullable<NetworkData["meta"]>["graph_window"] | null;
  windowStatusTitle: string | undefined;
  renderStats: NetworkRenderStats | null;
  projectionLabel: string | null;
  projectionTone: string;
  projection: NonNullable<NetworkData["meta"]>["graph_projection"];
  projectionBusy: boolean;
  recomputeProjection: NetworkData["recomputeProjection"];
}

export function CompactOntologyStatusOverlays({
  geographic,
  problemsOnly = false,
  pickMode,
  error,
  graphNodeCount,
  graphEdgeCount,
  meta,
  graphWindow,
  windowStatusTitle,
  renderStats,
  projectionLabel,
  projectionTone,
  projection,
  projectionBusy,
  recomputeProjection,
}: CompactOntologyStatusOverlaysProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // A map draws what is in view, so what it holds back is only worth a line
  // when some of the places themselves are missing.
  const showCounts = !problemsOnly || Boolean(graphWindow?.has_more_nodes);
  const showProjection =
    Boolean(projectionLabel) && !(problemsOnly && projection?.status === "fresh");
  return (
    <>
      {pickMode && (
        <div
          className="absolute left-1/2 top-2 z-20 flex -translate-x-1/2 items-center gap-2 rounded-md border selection-glass bg-background/90 px-3 py-2 text-sm backdrop-blur-sm"
          data-testid="pick-mode-banner"
          role="status"
        >
          {i18nRich(
            "<tag1> Pick mode — click a node to cite it as <tag0> {value0} </tag0>. </tag1>",
            {
              value0: pickMode.edgeType,
              tag0: (chunks) => (
                <code className="rounded bg-background px-1 py-0.5 text-xs">
                  {chunks}
                </code>
              ),
              tag1: (chunks) => <span>{chunks}</span>,
            },
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={pickMode.cancel}
            data-testid="pick-mode-cancel"
          >
            <IconX className="size-4" />
            {i18nT("Cancel")}
          </Button>
        </div>
      )}
      {error && (
        <div className="absolute left-1/2 top-2 z-10 -translate-x-1/2 rounded bg-destructive/90 px-2 py-0.5 text-caption text-destructive-foreground">
          {error}
        </div>
      )}
      <div
        className={
          problemsOnly
            ? "absolute bottom-2 left-2 z-10 flex flex-row-reverse items-center gap-2"
            : geographic
              ? "row-start-2 flex flex-row-reverse items-center gap-2 border-t border-border px-2 py-0.5"
              : "contents"
        }
      >
        {showCounts ? <div
          className={`flex min-w-0 items-center gap-1 text-caption text-muted-foreground ${geographic ? "" : "pointer-events-none absolute bottom-1 right-2 z-10 max-w-[calc(100%-12rem)]"}`}
          data-testid="network-graph-counts"
        >
          {i18nRich(
            "<tag0> {value0} {value1} nodes {value2} {value3} {value4} {value5} edges {value6} </tag0>",
            {
              value0: graphNodeCount.toLocaleString(getActiveLocale()),
              value1: meta?.total_entities
                ? `/${meta.total_entities.toLocaleString(getActiveLocale())}`
                : "",
              value2:
                renderStats && renderStats.visibleNodes < renderStats.loadedNodes
                  ? i18nT(" ({count} visible)", {
                      count: renderStats.visibleNodes.toLocaleString(
                        getActiveLocale(),
                      ),
                    })
                  : "",
              value3: " · ",
              value4: graphEdgeCount.toLocaleString(getActiveLocale()),
              value5: meta?.total_relationships
                ? `/${meta.total_relationships.toLocaleString(getActiveLocale())}`
                : "",
              value6:
                renderStats && renderStats.renderedEdges < renderStats.loadedEdges
                  ? i18nT(" ({count} drawn)", {
                      count: renderStats.renderedEdges.toLocaleString(
                        getActiveLocale(),
                      ),
                    })
                  : "",
              tag0: (chunks) => (
                <span className="truncate" title={windowStatusTitle}>
                  {chunks}
                </span>
              ),
            },
          )}
          {graphWindow &&
            (graphWindow.has_more_nodes || graphWindow.has_more_edges) && (
              <span className="rounded border border-border bg-background/70 px-1 py-0.5">
                {i18nT("Window")}
              </span>
            )}
        </div> : null}
        {showProjection && (
          <div
            className={`flex min-w-0 items-center gap-1 whitespace-nowrap rounded border px-2 py-1 text-caption shadow-sm backdrop-blur ${geographic ? "mr-auto" : "absolute bottom-1 left-2 z-10 max-w-[calc(100%-12rem)]"} ${projectionTone}`}
            role="status"
            title={projection?.execution?.last_error ?? undefined}
          >
            <span className="truncate">{projectionLabel}</span>
            {projection?.can_recompute && (
              <Button
                size="icon-xs"
                variant="ghost"
                className="pointer-events-auto -my-0.5 -mr-1 text-current hover:bg-current/10 hover:text-current"
                aria-label={i18nT("Recompute graph projection")}
                title={i18nT("Recompute graph projection")}
                disabled={projectionBusy}
                onClick={() => {
                  void recomputeProjection();
                }}
              >
                <IconRefresh
                  className={`size-3 ${projectionBusy ? "animate-spin" : ""}`}
                />
              </Button>
            )}
          </div>
        )}
      </div>
    </>
  );
}
