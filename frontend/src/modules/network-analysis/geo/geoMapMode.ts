import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

/**
 * How the geographic pane draws its entities.
 *
 * The three modes answer different questions and are not variations on one
 * another. ``points`` answers "where is this facility and what does it touch",
 * which is why it is the only mode that draws links. ``clusters`` answers "how
 * many are around here" without collapsing the identity of the ones that stand
 * alone. ``heat`` answers "where is the concentration" and deliberately draws
 * no individual entity at all: a density surface is a statement about an area,
 * and a dot on top of it would invite reading a point where the surface only
 * claims a neighbourhood. ``regions`` answers "how many per country or state"
 * and fills the boundaries themselves, so the reading is a count per named
 * place rather than a shape.
 */

export type GeoMapMode = "points" | "clusters" | "heat" | "regions";

export function parseGeoMapMode(value: unknown): GeoMapMode | null {
  return value === "points" || value === "clusters" || value === "heat" || value === "regions"
    ? value
    : null;
}

interface GeoMapModeSpec {
  /** Accessible name for the mode's control, and the tooltip's first line. */
  label: LocalizedText;
  /** What the mode answers, in the operator's language. */
  hint: LocalizedText;
  /**
   * Whether the pane draws every placed entity as itself.
   *
   * ONE flag rather than the three it was tempting to write (dots, arcs,
   * ambient names), because those three are not three decisions:
   * everything the points mode draws is per-entity, and an aggregate map draws
   * none of it. Three correlated booleans would be this one fact restated,
   * which is the shape ``NETWORK_VIEW_CAPABILITIES`` warns about, and four
   * places to keep in step for a distinction no mode makes. Split it when a
   * mode actually disagrees.
   *
   * Selection labels are exempt in every mode: they name what an operator
   * clicked, which no aggregate view may swallow.
   */
  drawsIndividualEntities: boolean;
}

export const GEO_MAP_MODES: Record<GeoMapMode, GeoMapModeSpec> = {
  points: {
    label: defineText("Points"),
    hint: defineText("Every placed entity, with its relationships"),
    drawsIndividualEntities: true,
  },
  clusters: {
    label: defineText("Clusters"),
    hint: defineText("Nearby entities grouped into counted bubbles"),
    drawsIndividualEntities: false,
  },
  heat: {
    label: defineText("Heat"),
    hint: defineText("Density of placed entities"),
    drawsIndividualEntities: false,
  },
  regions: {
    label: defineText("Regions"),
    hint: defineText("Entities counted by country or state"),
    drawsIndividualEntities: false,
  },
};

/** Control order, derived from the record so a mode cannot be added to one and
 *  forgotten in the other. Left to right is most detail to most aggregation,
 *  which is also the order an operator zooms out through. */
export const GEO_MAP_MODE_ORDER = Object.keys(GEO_MAP_MODES) as GeoMapMode[];
