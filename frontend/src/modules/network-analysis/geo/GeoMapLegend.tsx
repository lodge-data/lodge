import { useState } from "react";
import { IconX } from "@tabler/icons-react";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { formatNumber } from "@/lib/format";
import type { ColorLegendModel } from "../colorLegendModel";
import { GEO_ALERT_COLORS } from "./geoAlertLayers";
import type { GeoAssetMarkLegendEntry } from "./geoAssetMarkKey";
import { GEO_ACTION_RING_COLOR } from "./geoActionStyle";
import { AggregateKeySection, ColorKeySection, SectionTitle, type GeoAggregateKey } from "./GeoMapLegendSections";
import { GeoOverlayKeySection } from "./GeoOverlayKeySection";
import { keyedGeoOverlays, type GeoOverlay } from "./geoOverlays";
export type { GeoAggregateKey } from "./GeoMapLegendSections";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";
import type { GeoTrackLegendEntry } from "./geoTracks";

interface GeoMapLegendProps {
  /** Each operational row is EARNED by its layer: a key that lists a colour
   *  over a map with nothing of that colour is explaining things that are not
   *  there, which reads as noise on every deployment that never draws them. */
  /** The trajectory key's own rows, so a line on the map is named here by the
   *  code that drew it: a straight move between dated places, an approved
   *  road-backed plan, or source-supplied road geometry. */
  trackEntries?: readonly GeoTrackLegendEntry[];
  showAlerts?: boolean;
  showActionRings?: boolean;
  /** Add the execution encodings only while a plan is available. */
  showActionPlans?: boolean;
  /** Show an alternative key only when an alternative route is drawn. */
  showAlternativeRoute?: boolean;
  /** Selected route color when it follows the object's operational state. */
  routeState?: {
    color: readonly [number, number, number, number];
    label: string;
  } | null;
  /** State fills from the active "Color by: State" channel. */
  stateEntries?: readonly StateLegendEntry[];
  /** The key for the active colour channel -- entity type, cluster, or a
   *  property -- derived by the pane from the same model the canvas draws
   *  with, so the fills on the map and the swatches in this key are one
   *  decision. Null while state colouring supplies ``stateEntries`` instead. */
  colorLegend?: { label: LocalizedText; model: ColorLegendModel } | null;
  /** What the map is drawing instead of, or on top of, one dot per entity.
   *  The key follows the mode: bubbles are sized by count, the density
   *  surface and the region fills run a count ramp, and in those two the
   *  colour channel above is not on the map at all. */
  aggregate?: GeoAggregateKey | null;
  /** The history marks on the map, by colour: latest known place versus an
   *  earlier one. Present only while marks are drawn (all time, or a moving
   *  asset the scene cannot place). */
  markEntries?: readonly GeoAssetMarkLegendEntry[];
  /** The raster overlay catalogue and which overlays are on. The key carries
   *  their switches and legends, so a published app (no style dialog) can
   *  turn them on and read them. */
  overlays?: {
    catalogue: readonly GeoOverlay[];
    active: readonly string[];
    onActiveChange?: (ids: string[]) => void;
  } | null;
  /** Small embedded maps leave the map visible until the key is requested. */
  compact?: boolean;
}

export interface StateLegendEntry {
  color: string;
  label: LocalizedText;
  count?: number;
}

type LegendEntry = {
  color: string;
  label: LocalizedText;
  shape: "line" | "dot" | "ring";
  count?: number;
};

const rgb = (color: readonly [number, number, number, number]) =>
  `rgb(${color[0]} ${color[1]} ${color[2]})`;

const ALERT_ENTRY: LegendEntry = {
  color: rgb(GEO_ALERT_COLORS.critical),
  label: defineText("Alert"),
  shape: "ring",
};

const ACTION_RING_ENTRY: LegendEntry = {
  color: rgb(GEO_ACTION_RING_COLOR),
  label: defineText("Action available (live)"),
  shape: "ring",
};

const ACTION_ENTRIES: readonly LegendEntry[] = [
  {
    color: "rgb(14 165 233)",
    label: defineText("Planned recovery"),
    shape: "line",
  },
  {
    color: "rgb(245 158 11)",
    label: defineText("Alternative"),
    shape: "line",
  },
];

function Swatch({ entry }: { entry: LegendEntry }) {
  if (entry.shape === "ring") {
    return (
      <span
        aria-hidden
        className="size-2.5 shrink-0 rounded-full border-2"
        style={{ borderColor: entry.color }}
      />
    );
  }
  return (
    <span
      aria-hidden
      className={
        entry.shape === "line"
          ? "h-0.5 w-4 shrink-0 rounded-full"
          : "size-2.5 shrink-0 rounded-full"
      }
      style={{ backgroundColor: entry.color }}
    />
  );
}

/**
 * The map's operational color key. It lives on the map because the meaning of
 * a red road and a purple preview is spatial; sending it to the inspector
 * forces the operator to look away from the thing being interpreted.
 */
export function GeoMapLegend({
  trackEntries = [],
  showAlerts = false,
  showActionRings = false,
  showActionPlans = false,
  showAlternativeRoute = false,
  routeState = null,
  stateEntries = [],
  colorLegend = null,
  aggregate = null,
  markEntries = [],
  overlays = null,
  compact = false,
}: GeoMapLegendProps) {
  const { t: i18nT } = useI18n();
  const [preference, setPreference] = useState<boolean | null>(null);
  const open = preference ?? !compact;
  const entries = [
    ...trackEntries.map(
      (entry): LegendEntry => ({
        color: rgb(entry.color),
        label: entry.label,
        shape: "line",
      }),
    ),
    ...markEntries.map(
      (entry): LegendEntry => ({
        color: rgb(entry.color),
        label: entry.label,
        shape: "dot",
        count: entry.count,
      }),
    ),
    ...(showAlerts ? [ALERT_ENTRY] : []),
    ...(showActionRings ? [ACTION_RING_ENTRY] : []),
    ...(showActionPlans
      ? [
          routeState
            ? {
                color: rgb(routeState.color),
                label: defineText("Selected route · {value0}", {
                  value0: routeState.label,
                }),
                shape: "line" as const,
              }
            : ACTION_ENTRIES[0],
          ...(showAlternativeRoute ? [ACTION_ENTRIES[1]] : []),
        ]
      : []),
  ];

  // A key with nothing to explain is not collapsed, it is absent: rendering
  // an empty box (or its reopen button) would be chrome about nothing.
  // The density surface and the region fills replace the dots, so the colour
  // channel they would be keyed by is not on the map; bubbles sit among the
  // singletons, which still wear it.
  const colorKey = !aggregate || aggregate.kind === "clusters" ? colorLegend : null;
  const keyedOverlays = overlays
    ? keyedGeoOverlays(overlays.catalogue, overlays.active, Boolean(overlays.onActiveChange))
    : [];
  if (
    entries.length === 0 &&
    stateEntries.length === 0 &&
    !colorKey &&
    !aggregate &&
    keyedOverlays.length === 0
  ) {
    return null;
  }

  if (!open) {
    return (
      <button
        type="button"
        className="pointer-events-auto rounded-md border border-border/70 bg-background/90 px-2 py-1 text-caption font-semibold text-foreground shadow-md backdrop-blur hover:bg-background"
        aria-label={i18nT("Show map legend")}
        onClick={() => setPreference(true)}
        data-testid="show-geo-map-legend"
      >
        {i18nT("Legend")}
      </button>
    );
  }

  return (
    <div
      className="pointer-events-auto max-h-full w-52 max-w-full overflow-y-auto rounded-md border border-border/70 bg-background/90 p-2 shadow-md backdrop-blur"
      data-testid="geo-map-legend"
    >
      <div className="flex items-center justify-between gap-3">
        <div className="text-caption font-semibold uppercase tracking-wide text-muted-foreground">
          {i18nT("Map key")}
        </div>
        <CompactIconButton
          label={defineSourceText("Close map legend")}
          tooltip={defineSourceText("Close map legend")}
          size="icon-xs"
          className="size-5 text-muted-foreground hover:text-foreground"
          onClick={() => setPreference(false)}
        >
          <IconX size={13} stroke={1.8} aria-hidden />
        </CompactIconButton>
      </div>
      {entries.length > 0 ? (
        <ul className="mt-1.5 grid grid-cols-1 gap-1">
          {entries.map((entry) => (
            <li
              key={i18nT(entry.label)}
              className="flex min-w-0 items-center gap-1.5 text-caption"
            >
              <Swatch entry={entry} />
              <span className="min-w-0 truncate text-foreground/90">
                {i18nT(entry.label)}
              </span>
              {typeof entry.count === "number" ? (
                <span className="ml-auto shrink-0 tabular-nums text-[9px] text-muted-foreground">
                  {formatNumber(entry.count)}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {aggregate ? (
        <AggregateKeySection
          aggregate={aggregate}
          valueLabel={colorLegend ? i18nT(colorLegend.label) : null}
        />
      ) : null}
      {colorKey ? (
        <ColorKeySection
          label={i18nT(colorKey.label)}
          model={colorKey.model}
        />
      ) : null}
      {stateEntries.length > 0 ? (
        <>
          <SectionTitle>{i18nT("Entity state")}</SectionTitle>
          <ul className="mt-1 grid grid-cols-1 gap-1">
            {stateEntries.map((entry) => (
              <li
                key={i18nT(entry.label)}
                className="flex min-w-0 items-center gap-1.5 text-caption"
              >
                <span
                  aria-hidden
                  className="size-2.5 shrink-0 rounded-full"
                  style={{ backgroundColor: entry.color }}
                />
                <span className="min-w-0 truncate text-foreground/90">
                  {i18nT(entry.label)}
                </span>
                {typeof entry.count === "number" ? (
                  <span className="ml-auto shrink-0 tabular-nums text-[9px] text-muted-foreground">
                    {entry.count}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {keyedOverlays.length > 0 ? (
        <GeoOverlayKeySection
          overlays={keyedOverlays}
          active={overlays?.active ?? []}
          onActiveChange={overlays?.onActiveChange}
        />
      ) : null}
    </div>
  );
}
