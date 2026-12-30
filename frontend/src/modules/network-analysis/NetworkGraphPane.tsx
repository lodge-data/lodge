import { useCallback, useEffect, useState } from "react";
import {
  IconAdjustmentsHorizontal,
  IconCube3dSphere,
  IconMap2,
  IconTopologyStar3,
  IconX,
} from "@tabler/icons-react";
import { apiFetch, ApiRequestError } from "@/api/client";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { HeaderIconButton } from "./HeaderIconButton";
import { CenteredSpinner } from "./CenteredSpinner";
import { CompactOntologyPane } from "./CompactOntologyPane";
import {
  type NetworkSourceSelection,
  type NetworkViewMode,
  type PublicationSourceKind,
} from "./DatasetSwitcher";
import {
  paneViewMode,
  supportsPhysicalView,
  withViewMode,
} from "./networkViewMode";
import { NetworkPaneViewModeContext } from "./paneViewModeContext";
import {
  EntityPublicationBody,
  type EntityPublicationDetail,
} from "./EntityPublicationBody";
import { MappingNetworkBody } from "./MappingNetworkBody";
import { restoredSizeMetric } from "./nodeSize";
import type { SizeMetric } from "./types";
import {
  NetworkPaneControls,
  type NetworkControlSlots,
} from "./NetworkPaneControls";
import type { NetworkPaneHandleRef } from "./paneHandle";
import type { NodeSummaryCardOptions } from "./nodeSummaryCard";
import { SpatialWorldPane } from "./spatial/SpatialWorldPane";
import type { GeoActionSimulation } from "./geo/geoActionSimulation";
import { useWorldTimeController } from "./geo/useGeoTemporalController";
import {
  DEFAULT_NETWORK_PANE_VISIBILITY,
  type NetworkPaneVisibility,
} from "./networkPaneVisibility";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface NetworkGraphPaneProps {
  source: NetworkSourceSelection;
  onSourceChange: (next: NetworkSourceSelection) => void;
  onClose?: () => void;
  /** Shared detail panel target. When provided and a node is selected,
   *  the active pane portals node properties and relationships into it. */
  detailSlot?: HTMLElement | null;
  /** True when this pane is the currently-selected graph. */
  isActive?: boolean;
  embedded?: boolean;
  controlsOpen?: boolean;
  onControlsOpenChange?: (open: boolean) => void;
  /** Forwarded to the inner body so the workspace-level dispatcher
   *  can address this pane by index. */
  handleRef?: NetworkPaneHandleRef;
  /** Saved pane state used only for first-render data-hook defaults. */
  initialState?: Record<string, unknown> | null;
  visibility?: Partial<NetworkPaneVisibility>;
  /** Author customization for the node summary card (app embeds parse it
   *  out of ``embed_options.card``). */
  summaryCard?: NodeSummaryCardOptions | null;
  /** Receiver for the summary card's ``action`` links. */
  onCardLink?: (action: string, entityId: string) => void;
  /** Opens an entity's page for a card; embeds route it through their host. */
  onOpenEntityPage?: (entityId: string) => void;
}

/**
 * One graph cell in the multi-graph grid. Renders a compact header
 * (dataset switcher + close) and a body that dispatches on source
 * kind. Each pane is mounted under a stable React key in the parent
 * so simulation state is isolated across panes.
 *
 * Publication routing: ``source_kind`` from the dataset switcher
 * tells us up-front whether to render the mapping viewer or the
 * entity-snapshot viewer. Workspace state persisted before the
 * discriminator was plumbed through has no value — ``PublicationBody``
 * fetches the publication itself in that case and forwards the loaded
 * detail to the entity viewer so we don't pay a second round trip
 * for the same (potentially 50MB) JSONB payload.
 */
export function NetworkGraphPane({
  source,
  onSourceChange,
  onClose,
  detailSlot,
  isActive,
  embedded = false,
  controlsOpen = false,
  onControlsOpenChange,
  handleRef,
  initialState,
  visibility: visibilityOverrides,
  summaryCard,
  onCardLink,
  onOpenEntityPage,
}: NetworkGraphPaneProps) {
  const { t: i18nT } = useI18n();
  const [headerToolsSlot, setHeaderToolsSlot] = useState<HTMLElement | null>(
    null,
  );
  const [hiddenHeaderToolsSlot] = useState(() => document.createElement("div"));
  const view = paneViewMode(source);
  const initialSizeMetric = restoredSizeMetric(initialState);
  const temporal = useWorldTimeController<GeoActionSimulation>(
    initialState?.geo_temporal,
  );
  const [controlSlots, setControlSlots] = useState<NetworkControlSlots>({
    filter: null,
    legend: null,
    region: null,
  });
  const visibility = {
    ...DEFAULT_NETWORK_PANE_VISIBILITY,
    ...visibilityOverrides,
  };
  const [headerSearchSlot, setHeaderSearchSlot] =
    useState<HTMLDivElement | null>(null);
  const showSearch = visibility.search && source.kind === "ontology";
  const floating = embedded && view === "geographic";
  const [toolsOpen, setToolsOpen] = useState(false);
  const showHeader =
    showSearch ||
    visibility.viewSwitcher ||
    visibility.filters ||
    visibility.styling ||
    visibility.nodeSize ||
    (visibility.regions &&
      source.kind === "ontology" &&
      view === "geographic") ||
    visibility.canvasTools;
  const handleControlSlotChange = useCallback(
    (key: keyof NetworkControlSlots, slot: HTMLDivElement | null) => {
      setControlSlots((current) =>
        current[key] === slot ? current : { ...current, [key]: slot },
      );
    },
    [],
  );

  // The view mode is a property of the pane, so switching it is an
  // ordinary source change. That is what makes both surface hosts
  // work with no extra wiring: the URL host writes ``g{i}`` and the
  // workspace host runs ``commitGraphs`` -> snapshot -> settings_json.
  const handleViewChange = useCallback(
    (next: NetworkViewMode) => {
      if (next === paneViewMode(source)) return;
      onSourceChange(withViewMode(source, next));
    },
    [source, onSourceChange],
  );

  // Stable ``onResolved`` reference so ``PublicationBody``'s effect
  // doesn't refire on every render of this component. Without
  // ``useCallback`` the inline arrow would be a new identity each
  // render, the effect would treat it as a dep change, and the
  // discovery fetch would run twice.
  const handlePublicationResolved = useCallback(
    (resolved: PublicationSourceKind) => {
      if (source.kind !== "publication") return;
      if (source.source_kind === resolved) return;
      onSourceChange({ ...source, source_kind: resolved });
    },
    [source, onSourceChange],
  );

  return (
    <div className="relative flex h-full min-h-0 flex-col border-border">
      {showHeader ? (
        <div className={floating ? "absolute left-2 top-2 z-30 flex max-w-[calc(100%-1rem)] items-start gap-1" : "contents"}>
          {floating && (
            <HeaderIconButton
              label={defineSourceText("Map tools")}
              aria-expanded={toolsOpen || controlsOpen}
              className="shrink-0 border bg-card shadow-sm"
              onClick={() => {
                setToolsOpen(!(toolsOpen || controlsOpen));
                if (controlsOpen) onControlsOpenChange?.(false);
              }}
            >
              <IconAdjustmentsHorizontal className="size-4" />
            </HeaderIconButton>
          )}
        <div className={floating
          ? `${toolsOpen || controlsOpen ? "flex" : "hidden"} min-w-0 flex-wrap items-center gap-1 rounded-md border bg-card p-1 shadow-sm`
          : "flex items-center gap-2 border-b bg-card px-2 py-1.5"}>
          {/* The search field takes the row's first slot. The source
           *  dropdown that used to sit here is gone: a pane's source is set
           *  where the pane is created, and nobody switched it from here. */}
          {showSearch ? (
            <div
              ref={setHeaderSearchSlot}
              className="flex min-w-0 max-w-full items-center"
            />
          ) : null}
          {visibility.viewSwitcher && supportsPhysicalView(source) && (
            <ViewModeToggle view={view} onChange={handleViewChange} />
          )}
          <NetworkPaneControls
            showFilters={visibility.filters && view !== "spatial"}
            showLegend={
              (visibility.styling || visibility.nodeSize) &&
              source.kind === "ontology" &&
              view !== "spatial"
            }
            legendLabel={
              visibility.styling
                ? defineSourceText("Color and legend")
                : defineSourceText("Node size")
            }
            showRegions={
              visibility.regions &&
              source.kind === "ontology" &&
              view === "geographic"
            }
            filterOpen={controlsOpen}
            onFilterOpenChange={(open) => onControlsOpenChange?.(open)}
            onSlotChange={handleControlSlotChange}
          />
          {visibility.canvasTools ? (
            <div
              ref={setHeaderToolsSlot}
              className={floating ? "flex w-full min-w-0 items-center gap-1 overflow-x-auto" : "flex min-w-0 flex-1 items-center overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"}
            />
          ) : null}
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label={i18nT("Remove this graph")}
              className="rounded p-0.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
            >
              <IconX className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        </div>
      ) : null}
      <NetworkPaneViewModeContext.Provider value={view}>
        <div className="flex-1 min-h-0">
          {source.kind === "ontology" && view === "spatial" ? (
            <SpatialWorldPane
              temporal={temporal}
              visibility={visibility}
              headerToolsSlot={headerToolsSlot}
              headerSearchSlot={headerSearchSlot}
              detailSlot={detailSlot}
              isActive={isActive}
              initialState={initialState}
              handleRef={handleRef}
              summaryCard={summaryCard}
              onCardLink={onCardLink}
              onOpenEntityPage={onOpenEntityPage}
            />
          ) : source.kind === "ontology" ? (
            <CompactOntologyPane
              filterSlot={controlSlots.filter}
              legendSlot={controlSlots.legend}
              regionSlot={controlSlots.region}
              detailSlot={detailSlot}
              headerToolsSlot={
                visibility.canvasTools ? headerToolsSlot : hiddenHeaderToolsSlot
              }
              headerSearchSlot={headerSearchSlot}
              isActive={isActive}
              handleRef={handleRef}
              initialState={initialState}
              embedded={embedded}
              visibility={visibility}
              temporal={temporal}
              summaryCard={summaryCard}
              onCardLink={onCardLink}
              onOpenEntityPage={onOpenEntityPage}
            />
          ) : source.kind === "mapping" ? (
            <MappingNetworkBody
              mappingId={source.id}
              kind="live"
              showNodeSizeToggle={visibility.nodeSize}
              initialSizeMetric={initialSizeMetric}
              filterSlot={controlSlots.filter}
              detailSlot={detailSlot}
              isActive={isActive}
              handleRef={handleRef}
            />
          ) : (
            // ``key={source.id}`` resets the dispatcher's cached detail
            // / error when the user picks a different publication. We
            // intentionally do NOT include ``source.source_kind`` in
            // the key — when ``onResolved`` fills in the discriminator
            // mid-session we want to KEEP the dispatcher mounted so the
            // already-loaded detail can be forwarded into the body
            // without a second fetch.
            <PublicationBody
              key={source.id}
              publicationId={source.id}
              hintedKind={source.source_kind}
              filterSlot={controlSlots.filter}
              detailSlot={detailSlot}
              isActive={isActive}
              handleRef={handleRef}
              onResolved={handlePublicationResolved}
              showNodeSizeToggle={visibility.nodeSize}
              initialSizeMetric={initialSizeMetric}
            />
          )}
        </div>
      </NetworkPaneViewModeContext.Provider>
    </div>
  );
}

/** Peer projections of the ontology world. */
function ViewModeToggle({
  view,
  onChange,
}: {
  view: NetworkViewMode;
  onChange: (next: NetworkViewMode) => void;
}) {
  const { t: i18nT } = useI18n();
  const modes: Array<{
    value: NetworkViewMode;
    label: string;
    Icon: typeof IconMap2;
  }> = [
    {
      value: "relational",
      label: i18nT("Relational view"),
      Icon: IconTopologyStar3,
    },
    { value: "geographic", label: i18nT("Geographic view"), Icon: IconMap2 },
    { value: "spatial", label: i18nT("Spatial view"), Icon: IconCube3dSphere },
  ];
  return (
    <div
      role="group"
      aria-label={i18nT("Pane view mode")}
      className="inline-flex shrink-0 items-center gap-0.5 rounded-md border border-input bg-background p-0.5"
    >
      {modes.map(({ value, label, Icon }) => {
        const selected = view === value;
        return (
          <Tooltip key={value}>
            <TooltipTrigger asChild>
              <button
                type="button"
                onClick={() => onChange(value)}
                aria-pressed={selected}
                aria-label={label}
                className={`rounded px-1.5 py-0.5 ${
                  selected
                    ? "bg-accent text-accent-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
              </button>
            </TooltipTrigger>
            <TooltipContent>{label}</TooltipContent>
          </Tooltip>
        );
      })}
    </div>
  );
}

interface PublicationBodyProps {
  publicationId: string;
  hintedKind?: PublicationSourceKind;
  filterSlot?: HTMLElement | null;
  detailSlot?: HTMLElement | null;
  isActive?: boolean;
  handleRef?: NetworkPaneHandleRef;
  onResolved: (kind: PublicationSourceKind) => void;
  showNodeSizeToggle: boolean;
  initialSizeMetric: SizeMetric | null;
}

interface PublicationDispatchState {
  kind: PublicationSourceKind;
  /** Only populated when this dispatcher fetched it. The body
   *  reuses the same detail to avoid a second 50MB round trip. */
  detail?: EntityPublicationDetail;
}

/**
 * Routes a publication to the right viewer. When the dataset switcher
 * already knows ``source_kind`` (the new path) we render the body
 * directly. When the workspace state is legacy (no hint), we fetch
 * once to discover the kind, persist it via ``onResolved``, and reuse
 * the loaded detail in the entity branch so we don't double-fetch.
 */
function PublicationBody({
  publicationId,
  hintedKind,
  filterSlot,
  detailSlot,
  isActive,
  handleRef,
  onResolved,
  showNodeSizeToggle,
  initialSizeMetric,
}: PublicationBodyProps) {
  const [state, setState] = useState<PublicationDispatchState | null>(
    hintedKind ? { kind: hintedKind } : null,
  );
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (state || error) return;
    let cancelled = false;
    apiFetch<EntityPublicationDetail>(`/publications/${publicationId}`)
      .then((detail) => {
        if (cancelled) return;
        const kind = detail.payload?.source_kind;
        if (kind === "entities" || kind === "mapping") {
          setState({ kind, detail });
          onResolved(kind);
        } else {
          setError(
            defineSourceText(
              "This publication has an unknown shape. It may be from an older or unsupported source type.",
            ),
          );
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const msg =
          err instanceof ApiRequestError
            ? (err.detail ?? err.message)
            : err instanceof Error
              ? err.message
              : "Failed to load publication";
        setError(msg);
      });
    return () => {
      cancelled = true;
    };
  }, [publicationId, state, error, onResolved]);

  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-destructive">
        {error}
      </div>
    );
  }
  if (!state) {
    return <CenteredSpinner />;
  }
  if (state.kind === "entities") {
    return (
      <EntityPublicationBody
        publicationId={publicationId}
        filterSlot={filterSlot}
        detailSlot={detailSlot}
        isActive={isActive}
        handleRef={handleRef}
        initialDetail={state.detail}
        showNodeSizeToggle={showNodeSizeToggle}
        initialSizeMetric={initialSizeMetric}
      />
    );
  }
  return (
    <MappingNetworkBody
      mappingId={publicationId}
      kind="publication"
      showNodeSizeToggle={showNodeSizeToggle}
      initialSizeMetric={initialSizeMetric}
      filterSlot={filterSlot}
      detailSlot={detailSlot}
      isActive={isActive}
      handleRef={handleRef}
    />
  );
}
