/**
 * One person reads as one mark, and the key accounts for every colour.
 *
 * The case this pins came off a live alumni map: people placed from their
 * location history were drawn twice in two encodings -- a blue type dot from
 * the map build, and an amber "Latest known place" from the history read for
 * the ones the build did not have yet -- and the key counted "person 142" and
 * "Latest known place 58" for one population of 225.
 */

import { describe, expect, it } from "vitest";

import { defineText } from "@/lib/i18n";

import { NO_VALUE_COLOR } from "@lodge-labs/gpu-graph";
import type { ColorLegendModel } from "../colorLegendModel";
import { paletteColorAt } from "../nodeColorSource";
import { COLOR_SELECTION_ENTITY_TYPE, type ColorSelection } from "../types";
import {
  colorLegendWithDatedPlaces,
  geoAssetMarkFill,
  geoAssetMarkLegend,
  geoDatedPlaceKeyCounts,
  type GeoDatedPlaceColorSource,
} from "./geoAssetMarkKey";
import type { GeoAssetMark } from "./geoAssetMarks";
import { GEO_TRACK_PALETTE } from "./geoTracks";

const BUILT_FILL = [10, 20, 30, 255];

function source(
  colorSelection: ColorSelection = COLOR_SELECTION_ENTITY_TYPE,
): GeoDatedPlaceColorSource {
  // The build has one person, "ada", at node 0; "new" was created after it.
  return {
    scene: {
      getNodeIndexById: (id) => (id === "ada" ? 0 : undefined),
      nodeFillColors: new Uint8ClampedArray(BUILT_FILL),
    },
    graph: { entityTypes: ["organization", "person"] },
    colorSelection,
  };
}

function mark(
  entityId: string,
  fields: Partial<GeoAssetMark> = {},
): GeoAssetMark {
  return {
    entityId,
    entityName: entityId,
    entityType: "person",
    sourceKey: "native:native-observations:native-observations",
    position: [-89.4, 43.07],
    atEpochSeconds: 0,
    ageSeconds: 0,
    stale: false,
    dated: true,
    ...fields,
  };
}

describe("geoAssetMarkFill", () => {
  const fill = geoAssetMarkFill("dark", source());

  it("draws a dated place in its entity's own node colour when the build has it", () => {
    expect(fill(mark("ada"))).toEqual(BUILT_FILL);
  });

  it("draws a dated place the build lacks in its type's colour, never amber", () => {
    expect(fill(mark("new"))).toEqual(paletteColorAt(1));
    expect(fill(mark("new"))).not.toEqual(GEO_TRACK_PALETTE.dark.observed);
  });

  it("uses the no-value colour when the pane colours by something the mark lacks", () => {
    const byProperty = geoAssetMarkFill(
      "dark",
      source({ kind: "property", key: "class_year" }),
    );
    expect(byProperty(mark("new"))).toEqual(NO_VALUE_COLOR);
    // A built entity still wears exactly what its dot wears.
    expect(byProperty(mark("ada"))).toEqual(BUILT_FILL);
  });

  it("keeps amber and grey for telemetry, and grey for an earlier place", () => {
    const palette = GEO_TRACK_PALETTE.dark;
    expect(fill(mark("truck", { dated: false }))).toEqual(palette.observed);
    expect(fill(mark("truck", { dated: false, stale: true }))).toEqual(
      palette.staleAsset,
    );
    expect(fill(mark("ada", { stale: true }))).toEqual(palette.staleAsset);
  });
});

describe("the map key", () => {
  const typeLegend = {
    label: defineText("Entity type"),
    model: {
      kind: "categorical",
      rows: [
        {
          key: "type-organization",
          label: "organization",
          color: "#000",
          count: 208,
        },
        { key: "type-person", label: "person", color: "#111", count: 142 },
      ],
      hiddenCount: 0,
      noValueCount: null,
    } satisfies ColorLegendModel,
  };

  it("counts a dated place the build lacks on its type's row, once per entity", () => {
    const marks = [mark("ada"), mark("new"), mark("new"), mark("new-2")];
    const counts = geoDatedPlaceKeyCounts(marks, source());
    expect([...counts.byType]).toEqual([["person", 2]]);

    const { legend, unkeyedNoValue } = colorLegendWithDatedPlaces(
      typeLegend,
      counts,
    );
    const rows = legend?.model.kind === "categorical" ? legend.model.rows : [];
    expect(rows.map((row) => [row.key, row.count])).toEqual([
      ["type-organization", 208],
      ["type-person", 144],
    ]);
    expect(unkeyedNoValue).toBe(0);
    // The mark key no longer explains dated places with a colour of their own.
    expect(geoAssetMarkLegend(marks, "dark", { history: false })).toEqual([]);
  });

  it("puts dated places with no colour on the colour key's no-value row when it has one", () => {
    const propertySource = source({ kind: "property", key: "class_year" });
    const counts = geoDatedPlaceKeyCounts([mark("new")], propertySource);
    const propertyLegend = {
      label: defineText("No value"),
      model: {
        kind: "numeric",
        min: 1990,
        max: 2024,
        gradient: "",
        noValueCount: 3,
      },
    } satisfies {
      label: ReturnType<typeof defineText>;
      model: ColorLegendModel;
    };
    const merged = colorLegendWithDatedPlaces(propertyLegend, counts);
    expect(merged.legend?.model).toMatchObject({ noValueCount: 4 });
    expect(merged.unkeyedNoValue).toBe(0);
  });

  it("keys no-value dated places itself when the colour key has no such row", () => {
    const counts = geoDatedPlaceKeyCounts(
      [mark("new")],
      source({ kind: "community" }),
    );
    const merged = colorLegendWithDatedPlaces(null, counts);
    expect(merged.unkeyedNoValue).toBe(1);
    expect(
      geoAssetMarkLegend([mark("new")], "dark", {
        history: false,
        unkeyedNoValue: 1,
      }),
    ).toEqual([
      { color: NO_VALUE_COLOR, label: defineText("No value"), count: 1 },
    ]);
  });

  it("names telemetry colours for what they mean and counts them", () => {
    const rows = geoAssetMarkLegend(
      [
        mark("truck", { dated: false }),
        mark("truck", { dated: false, stale: true }),
        mark("ada", { stale: true }),
        mark("ada"),
      ],
      "dark",
      { history: true },
    );
    expect(rows.map((row) => [row.label, row.count, row.color])).toEqual([
      [defineText("Latest known place"), 1, GEO_TRACK_PALETTE.dark.observed],
      [defineText("Earlier place"), 2, GEO_TRACK_PALETTE.dark.staleAsset],
    ]);
    expect(
      geoAssetMarkLegend(
        [mark("truck", { dated: false, stale: true })],
        "light",
        {
          history: false,
        },
      )[0]?.label,
    ).toEqual(defineText("Stale position"));
    expect(geoAssetMarkLegend([], "dark", { history: true })).toEqual([]);
  });
});
