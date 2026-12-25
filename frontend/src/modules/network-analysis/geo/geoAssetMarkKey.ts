/**
 * What colour a location-history mark wears, and how the map key accounts for it.
 *
 * TWO KINDS OF MARK, TWO ANSWERS. A live feed reports positions: a truck's
 * latest fix is news, and how old it is matters, so it wears the amber "Latest
 * known place" (grey once stale) with its age beside it. A dated place is a
 * different kind of fact: where a person lives or works, valid from one date to
 * another. For a type placed from its location history, the latest dated place
 * IS the entity's dot. Drawing it in amber beside a blue dot of the same person
 * said there were two things where there was one, and a key reading "person
 * 142" beside "Latest known place 58" counted one population twice.
 *
 * So a dated place at the entity's current place is drawn as the entity: in the
 * colour its node wears under the pane's colour mode, counted on its type's row
 * of the key. Only earlier places, shown when the operator asks for history,
 * get the grey "Earlier place".
 */

import { defineText, type LocalizedText } from "@/lib/i18n";

import { NO_VALUE_COLOR } from "@lodge-labs/gpu-graph";
import { entityTypeRowKey, type ColorLegendModel } from "../colorLegendModel";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import { paletteColorAt, type Rgba } from "../nodeColorSource";
import type { ColorSelection } from "../types";
import type { GeoTheme } from "./geoBasemap";
import type { GeoAssetMark } from "./geoAssetMarks";
import { nodeFillAt, type GeoScene } from "./geoScene";
import { GEO_TRACK_PALETTE } from "./geoTracks";

type MarkStyleFields = Pick<
  GeoAssetMark,
  "entityId" | "entityType" | "stale" | "dated"
>;

/** The colour a mark wears on the map, in the spiderfy fan, and in the key. */
export type GeoAssetMarkFill = (mark: MarkStyleFields) => Rgba;

/** A dated place standing where the entity is now: the entity itself. */
export function isCurrentDatedPlace(
  mark: Pick<GeoAssetMark, "stale" | "dated">,
): boolean {
  return Boolean(mark.dated) && !mark.stale;
}

export interface GeoDatedPlaceColorSource {
  scene: Pick<GeoScene, "getNodeIndexById" | "nodeFillColors"> | null;
  graph: Pick<PackedNetworkBinaryGraph, "entityTypes"> | null;
  colorSelection: ColorSelection;
}

/**
 * Where a current dated place's colour comes from.
 *
 * ``node``: the map build has this entity, so it wears exactly its node's
 * colour in every colour mode. ``type``: the build does not have it yet (it
 * was created after the last build), but the pane colours by type and the
 * type has a colour, so it wears that and counts on the type's row. ``none``:
 * neither is known; it is drawn in the no-value colour and keyed as such.
 */
type DatedPlaceColorSource =
  | { kind: "node"; index: number }
  | { kind: "type"; paletteIndex: number }
  | { kind: "none" };

function datedPlaceColorSource(
  mark: Pick<GeoAssetMark, "entityId" | "entityType">,
  { scene, graph, colorSelection }: GeoDatedPlaceColorSource,
): DatedPlaceColorSource {
  const index = scene?.getNodeIndexById(mark.entityId);
  if (index !== undefined) return { kind: "node", index };
  // The renderer assigns a type its palette slot by position in this table.
  const paletteIndex =
    colorSelection.kind === "entity_type"
      ? (graph?.entityTypes.indexOf(mark.entityType) ?? -1)
      : -1;
  return paletteIndex >= 0 ? { kind: "type", paletteIndex } : { kind: "none" };
}

/** One fill for every mark: dated places as their entity, the rest by meaning.
 *  Memoized per entity, since deck asks again for every marker on every frame. */
export function geoAssetMarkFill(
  theme: GeoTheme,
  source: GeoDatedPlaceColorSource,
): GeoAssetMarkFill {
  const palette = GEO_TRACK_PALETTE[theme];
  const datedFills = new Map<string, Rgba>();
  return (mark) => {
    if (!isCurrentDatedPlace(mark)) {
      return mark.stale ? palette.staleAsset : palette.observed;
    }
    let fill = datedFills.get(mark.entityId);
    if (!fill) {
      const from = datedPlaceColorSource(mark, source);
      fill =
        from.kind === "node" && source.scene
          ? nodeFillAt(source.scene, from.index)
          : from.kind === "type"
            ? paletteColorAt(from.paletteIndex)
            : NO_VALUE_COLOR;
      datedFills.set(mark.entityId, fill);
    }
    return fill;
  };
}

export interface GeoAssetMarkLegendEntry {
  color: [number, number, number, number];
  label: LocalizedText;
  count: number;
}

/** The current dated places the map build does not count yet, by where the
 *  key accounts for them. Places of entities the build has are already on
 *  their type's row and are not counted again. */
export interface GeoDatedPlaceKeyCounts {
  byType: ReadonlyMap<string, number>;
  noValue: number;
}

export function geoDatedPlaceKeyCounts(
  marks: readonly GeoAssetMark[],
  source: GeoDatedPlaceColorSource,
): GeoDatedPlaceKeyCounts {
  const byType = new Map<string, number>();
  let noValue = 0;
  const seen = new Set<string>();
  for (const mark of marks) {
    if (!isCurrentDatedPlace(mark) || seen.has(mark.entityId)) continue;
    seen.add(mark.entityId);
    const from = datedPlaceColorSource(mark, source);
    if (from.kind === "type") {
      byType.set(mark.entityType, (byType.get(mark.entityType) ?? 0) + 1);
    } else if (from.kind === "none") {
      noValue += 1;
    }
  }
  return { byType, noValue };
}

type ColorLegend = { label: LocalizedText; model: ColorLegendModel };

/**
 * The colour key with the dated places it does not count yet folded in, so
 * "person 225" counts every person on the map. ``unkeyedNoValue`` is the
 * no-value count the colour key has no row to carry; the mark key shows it.
 */
export function colorLegendWithDatedPlaces(
  legend: ColorLegend | null,
  counts: GeoDatedPlaceKeyCounts,
): { legend: ColorLegend | null; unkeyedNoValue: number } {
  if (!legend) return { legend, unkeyedNoValue: counts.noValue };
  const model = withTypeCounts(legend.model, counts);
  if (model.kind === "empty" || model.noValueCount === null) {
    return { legend: { ...legend, model }, unkeyedNoValue: counts.noValue };
  }
  return {
    legend: {
      ...legend,
      model: { ...model, noValueCount: model.noValueCount + counts.noValue },
    },
    unkeyedNoValue: 0,
  };
}

function withTypeCounts(
  model: ColorLegendModel,
  counts: GeoDatedPlaceKeyCounts,
): ColorLegendModel {
  if (model.kind !== "categorical" || counts.byType.size === 0) return model;
  return {
    ...model,
    rows: model.rows.map((row) => {
      for (const [entityType, added] of counts.byType) {
        if (row.key === entityTypeRowKey(entityType) && row.count !== null) {
          return { ...row, count: row.count + added };
        }
      }
      return row;
    }),
  };
}

/**
 * The mark key: each colour a mark can wear that the colour key does not
 * already explain, named for what it means and counted. Current dated places
 * wear their entity's colour and are keyed with it, so they have no row here
 * except the ones with no colour to wear (``unkeyedNoValue``).
 */
export function geoAssetMarkLegend(
  marks: readonly Pick<GeoAssetMark, "stale" | "dated">[],
  theme: GeoTheme,
  {
    history,
    unkeyedNoValue = 0,
  }: { history: boolean; unkeyedNoValue?: number },
): GeoAssetMarkLegendEntry[] {
  const palette = GEO_TRACK_PALETTE[theme];
  const keyed = marks.filter((mark) => !isCurrentDatedPlace(mark));
  const stale = keyed.filter((mark) => mark.stale).length;
  const current = keyed.length - stale;
  const rows: GeoAssetMarkLegendEntry[] = [];
  if (current > 0) {
    rows.push({
      color: palette.observed,
      label: defineText("Latest known place"),
      count: current,
    });
  }
  if (stale > 0) {
    rows.push({
      color: palette.staleAsset,
      label: history
        ? defineText("Earlier place")
        : defineText("Stale position"),
      count: stale,
    });
  }
  if (unkeyedNoValue > 0) {
    rows.push({
      color: NO_VALUE_COLOR,
      label: defineText("No value"),
      count: unkeyedNoValue,
    });
  }
  return rows;
}
