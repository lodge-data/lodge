import { useMemo } from "react";

import { formatNumber } from "@/lib/format";
import {
  buildColorLegendModel,
  NO_VALUE_SWATCH,
  type ColorLegendModel,
} from "./colorLegendModel";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import {
  colorSelectionFromValue,
  colorSelectionValue,
  type ColorPropertyOption,
  type ColorSelection,
  type SizeMetric,
} from "./types";
import { NodeSizeToggle } from "./NodeSizeToggle";
import { viewToggleClass } from "./viewToggleClass";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export interface NetworkGraphLegendProps {
  entityTypeColors?: ReadonlyMap<string, string>;
  selection: ColorSelection;
  onSelectionChange: (selection: ColorSelection) => void;
  /** Colourable properties from the capability endpoint. Never a hardcoded
   *  list: only the server knows which properties its packer will accept. */
  propertyOptions: readonly ColorPropertyOption[];
  /** The artifact currently drawn. Carries the packed value table or ramp
   *  domain when a property selection has been served. */
  graph: PackedNetworkBinaryGraph | null;
  /** Entity type names in the SAME order the renderer assigns palette
   *  indices, so swatch N here is the colour the canvas actually drew. */
  entityTypes: readonly string[];
  typeCounts?: Record<string, number> | null;
  communityCount?: number | null;
  /** An artifact is in flight. Only affects what the legend says while a
   *  chosen property has not arrived. */
  loading?: boolean;
  showIsolatedNodes: boolean;
  isolatedNodeCount: number;
  onShowIsolatedNodesChange: (show: boolean) => void;
  /** Whether node names are drawn. Applies to both spaces, which is why it
   *  sits here rather than in the map-only chrome below. */
  showLabels: boolean;
  onShowLabelsChange: (show: boolean) => void;
  /** What nodes are sized by; the toggle switches uniform and connections. */
  sizeMetric: SizeMetric;
  onSizeMetricChange: (metric: SizeMetric) => void;
  /** Colour, key, and the other view toggles. False when an app embed hides
   *  styling but keeps the size toggle, so the panel holds only that. */
  showColor?: boolean;
  showNodeSize?: boolean;
  /** Opens the map style dialog; present only on a geographic pane, whose
   *  ground has cartography to choose. */
  onOpenMapStyle?: () => void;
}

/**
 * The colour-by control and the key it explains, in the pane's shared rail.
 *
 * It used to float over the canvas. In a four-up grid that cost roughly a tenth
 * of the cell it was explaining, which is the wrong trade for a control most
 * operators touch once a session. It lives with the filters now, alongside the
 * rest of the "what is this pane showing" chrome.
 *
 * Type and Cluster stay in the same dropdown as the properties. They are what
 * people reach for most, and demoting them to a second control for a purer
 * abstraction would be a downgrade.
 */
export function NetworkGraphLegend({
  entityTypeColors,
  selection,
  onSelectionChange,
  propertyOptions,
  graph,
  entityTypes,
  typeCounts,
  communityCount,
  loading = false,
  showIsolatedNodes,
  isolatedNodeCount,
  onShowIsolatedNodesChange,
  showLabels,
  onShowLabelsChange,
  sizeMetric,
  onSizeMetricChange,
  showColor = true,
  showNodeSize = true,
  onOpenMapStyle,
}: NetworkGraphLegendProps) {
  const { t: i18nT } = useI18n();
  const activeOption = useMemo(
    () =>
      selection.kind === "property"
        ? (propertyOptions.find((option) => option.key === selection.key) ??
          null)
        : null,
    [propertyOptions, selection],
  );

  const legend = useMemo(
    () =>
      buildColorLegendModel({
        selection,
        graph,
        entityTypes,
        entityTypeColors,
        typeCounts,
        communityCount,
        option: activeOption,
        loading,
      }),
    [
      activeOption,
      communityCount,
      entityTypes,
      entityTypeColors,
      graph,
      loading,
      selection,
      typeCounts,
    ],
  );

  return (
    <div
      data-testid="network-graph-legend"
      className="flex flex-col gap-1.5 rounded-md border border-border/60 bg-background/60 p-2"
    >
      {showColor ? (
        <>
          <label className="flex items-center gap-1.5">
            <span className="text-caption text-muted-foreground">
              {i18nT("Color by")}
            </span>
            <select
              data-testid="color-by-select"
              value={colorSelectionValue(selection)}
              onChange={(event) =>
                onSelectionChange(colorSelectionFromValue(event.target.value))
              }
              className="ml-auto min-w-0 flex-1 rounded border border-border bg-background px-1.5 py-0.5 text-caption text-foreground"
            >
              <option value={colorSelectionValue({ kind: "entity_type" })}>
                {i18nT("Type")}
              </option>
              <option value={colorSelectionValue({ kind: "community" })}>
                {i18nT("Cluster")}
              </option>
              {/* State sits with Type and Cluster rather than among the properties
               *  because it is not one: it costs no change to the artifact, and it
               *  answers what an object is DOING rather than what it is. It is
               *  drawn by the geographic pane, which owns the sidecar the states
               *  come from. */}
              <option value={colorSelectionValue({ kind: "object_state" })}>
                {i18nT("State")}
              </option>
              {propertyOptions.map((option) => (
                <option
                  key={option.key}
                  value={colorSelectionValue({
                    kind: "property",
                    key: option.key,
                  })}
                  // A property the server will not pack is shown and disabled, not
                  // dropped: absent from a list of everything else the ontology
                  // declares, it reads as a bug rather than as a limit.
                  disabled={!option.colorable}
                >
                  {option.label}
                  {option.colorable ? "" : i18nT("(cannot be coloured)")}
                </option>
              ))}
            </select>
          </label>
          <ColorLegendBody legend={legend} />
          <button
            type="button"
            aria-pressed={showIsolatedNodes}
            onClick={() => onShowIsolatedNodesChange(!showIsolatedNodes)}
            className={viewToggleClass(showIsolatedNodes)}
          >
            {i18nT("Show isolated nodes")}
            <span className="float-right tabular-nums">
              {isolatedNodeCount.toLocaleString(getActiveLocale())}
            </span>
          </button>
          {/* Names are decluttered rather than capped, so this is a preference
           *  and not a performance escape hatch: an operator reading shape rather
           *  than identity wants the graph without text over it. */}
          <button
            type="button"
            aria-pressed={showLabels}
            data-testid="toggle-show-labels"
            onClick={() => onShowLabelsChange(!showLabels)}
            className={viewToggleClass(showLabels)}
          >
            {i18nT("Show labels")}
          </button>
        </>
      ) : null}
      {/* Off by default: every node draws at one size until the operator
       *  asks for hubs to stand out. Persisted with the pane's other view
       *  settings as ``node_size``. */}
      {showNodeSize ? (
        <NodeSizeToggle sizeMetric={sizeMetric} onChange={onSizeMetricChange} />
      ) : null}
      {showColor && onOpenMapStyle ? (
        <button
          type="button"
          data-testid="open-map-style"
          onClick={onOpenMapStyle}
          className="w-full rounded border border-border px-1.5 py-1 text-left text-caption font-medium text-muted-foreground hover:bg-surface-hover hover:text-foreground"
        >
          {i18nT("Map style...")}
        </button>
      ) : null}
    </div>
  );
}

function ColorLegendBody({ legend }: { legend: ColorLegendModel }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (legend.kind === "empty") {
    return (
      <p
        data-testid="color-legend-empty"
        className="text-caption leading-snug text-muted-foreground"
      >
        {i18nT(legend.message)}
      </p>
    );
  }

  if (legend.kind === "numeric") {
    return (
      <div data-testid="color-legend-ramp" className="flex flex-col gap-1">
        <div
          aria-hidden
          className="h-2 w-full rounded-sm"
          style={{ background: legend.gradient }}
        />
        <div className="flex items-center justify-between text-caption tabular-nums text-muted-foreground">
          <span>{formatNumber(legend.min)}</span>
          <span>{formatNumber(legend.max)}</span>
        </div>
        {legend.noValueCount > 0 ? (
          <NoValueRow count={legend.noValueCount} />
        ) : null}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1">
      {/* Scrolls rather than truncates — same contract as the map key. */}
      <ul className="max-h-56 space-y-0.5 overflow-y-auto overscroll-contain pr-1">
        {legend.rows.map((row) => (
          <li key={row.key} className="flex items-center gap-1.5 text-caption">
            <span
              aria-hidden
              className="h-2 w-2 shrink-0 rounded-full"
              style={{ backgroundColor: row.color }}
            />
            <span className="truncate text-foreground/90">
              {i18nT(row.label)}
            </span>
            {row.count !== null ? (
              <span className="ml-auto shrink-0 tabular-nums text-muted-foreground">
                {row.count.toLocaleString(getActiveLocale())}
              </span>
            ) : null}
          </li>
        ))}
      </ul>
      {legend.hiddenCount > 0 ? (
        <div className="text-caption text-muted-foreground">
          {i18nRich("+ {value0} more", { value0: legend.hiddenCount })}
        </div>
      ) : null}
      {legend.noValueCount !== null && legend.noValueCount > 0 ? (
        <NoValueRow count={legend.noValueCount} />
      ) : null}
    </div>
  );
}

/** The unset bucket, named. Without it an operator reads a grey dot as the
 *  bottom of the ramp, which for a capacity is the difference between "small"
 *  and "we never recorded one". */
function NoValueRow({ count }: { count: number }) {
  const { t: i18nT } = useI18n();
  return (
    <div
      data-testid="color-legend-no-value"
      className="flex items-center gap-1.5 text-caption"
    >
      <span
        aria-hidden
        className="h-2 w-2 shrink-0 rounded-full border border-border"
        style={{ backgroundColor: NO_VALUE_SWATCH }}
      />
      <span className="text-foreground/90">{i18nT("No value")}</span>
      <span className="ml-auto shrink-0 tabular-nums text-muted-foreground">
        {formatNumber(count)}
      </span>
    </div>
  );
}
