import { describe, expect, it } from "vitest";

import { buildColorLegendModel } from "./colorLegendModel";
import type {
  PackedColorProperty,
  PackedNetworkBinaryGraph,
} from "./network-binary-format";
import type { ColorPropertyOption } from "./types";

/** A packed artifact carrying just enough for the legend's resolver. The
 *  arrays are not decoration: the legend reads the colour source the canvas
 *  builds, and that source is built against the artifact's arrays. */
function graph(colorProperty?: PackedColorProperty): PackedNetworkBinaryGraph {
  return {
    entityTypes: [],
    ...(colorProperty ? { colorProperty } : {}),
    arrays: {
      nodeColorCode: new Uint8Array(),
      nodeColorValue: new Float32Array(),
      nodeCommunity: new Int32Array(),
      nodeEntityTypeCode: new Uint8Array(),
    },
  } as unknown as PackedNetworkBinaryGraph;
}

const TIER_OPTION: ColorPropertyOption = {
  key: "tier",
  label: "Tier",
  colorable: true,
};

describe("buildColorLegendModel", () => {
  it("uses the same declared and fallback colors as the renderer", () => {
    const legend = buildColorLegendModel({
      selection: { kind: "entity_type" },
      graph: null,
      entityTypes: ["facility", "supplier"],
      entityTypeColors: new Map([["facility", "#1267ab"]]),
    });
    expect(legend.kind).toBe("categorical");
    if (legend.kind !== "categorical") return;
    expect(legend.rows.map((row) => row.color)).toEqual([
      "rgba(18, 103, 171, 1.000)",
      "rgba(245, 158, 11, 1.000)",
    ]);
  });

  it("keeps entity types in the palette order the renderer assigned", () => {
    const legend = buildColorLegendModel({
      selection: { kind: "entity_type" },
      graph: null,
      entityTypes: ["facility", "supply_program"],
      typeCounts: { facility: 79 },
    });

    expect(legend.kind).toBe("categorical");
    if (legend.kind !== "categorical") return;
    expect(legend.rows.map((row) => row.label)).toEqual([
      "facility",
      "supply program",
    ]);
    expect(legend.rows[0].count).toBe(79);
    expect(legend.noValueCount).toBeNull();
  });

  it("lists every value up to the DOM guard, then reports the remainder", () => {
    // A realistic cardinality renders fully — the list scrolls instead of
    // truncating at a dozen rows.
    const full = buildColorLegendModel({
      selection: { kind: "community" },
      graph: null,
      entityTypes: [],
      communityCount: 20,
    });
    expect(full.kind).toBe("categorical");
    if (full.kind !== "categorical") return;
    expect(full.rows).toHaveLength(20);
    expect(full.hiddenCount).toBe(0);

    // Pathological cardinality still caps: thousands of rows would freeze
    // the pane, and the repeating palette stopped keying anything long ago.
    const capped = buildColorLegendModel({
      selection: { kind: "community" },
      graph: null,
      entityTypes: [],
      communityCount: 450,
    });
    expect(capped.kind).toBe("categorical");
    if (capped.kind !== "categorical") return;
    expect(capped.rows).toHaveLength(200);
    expect(capped.hiddenCount).toBe(250);
  });

  it("lists categorical property values with their counts and the unset bucket", () => {
    const legend = buildColorLegendModel({
      selection: { kind: "property", key: "tier" },
      graph: graph({
        key: "tier",
        kind: "categorical",
        values: ["prime", "tier-2"],
        counts: [31, 22],
        nullCount: 5,
      overflowValueCount: 0,
      overflowBucketCount: 0,
      }),
      entityTypes: ["facility"],
      option: TIER_OPTION,
    });

    expect(legend.kind).toBe("categorical");
    if (legend.kind !== "categorical") return;
    expect(legend.rows.map((row) => [row.label, row.count])).toEqual([
      ["prime", 31],
      ["tier-2", 22],
    ]);
    expect(legend.noValueCount).toBe(5);
  });

  it("gives a numeric property a labelled ramp rather than swatches", () => {
    const legend = buildColorLegendModel({
      selection: { kind: "property", key: "capacity_units" },
      graph: graph({
        key: "capacity_units",
        kind: "numeric",
        min: 38,
        max: 900,
        nullCount: 5,
      }),
      entityTypes: ["facility"],
      option: {
        key: "capacity_units",
        label: "Capacity units",
        colorable: true,
      },
    });

    expect(legend.kind).toBe("numeric");
    if (legend.kind !== "numeric") return;
    expect(legend.min).toBe(38);
    expect(legend.max).toBe(900);
    expect(legend.gradient).toContain("linear-gradient");
    expect(legend.noValueCount).toBe(5);
  });

  it("says a property is loading only while an artifact is in flight", () => {
    const args = {
      selection: { kind: "property", key: "tier" } as const,
      graph: null,
      entityTypes: ["facility"],
      option: TIER_OPTION,
    };

    const pending = buildColorLegendModel({ ...args, loading: true });
    const settled = buildColorLegendModel({ ...args, loading: false });

    expect(pending.kind).toBe("empty");
    expect(settled.kind).toBe("empty");
    if (pending.kind !== "empty" || settled.kind !== "empty") return;
    expect(pending.message).toContain("Loading Tier");
    expect(settled.message).toContain("not in this view's artifact");
  });

  it("states when nothing in the view carries the property", () => {
    const categorical = buildColorLegendModel({
      selection: { kind: "property", key: "tier" },
      graph: graph({
        key: "tier",
        kind: "categorical",
        values: [],
        counts: [],
        nullCount: 74,
      overflowValueCount: 0,
      overflowBucketCount: 0,
      }),
      entityTypes: ["facility"],
      option: TIER_OPTION,
    });

    expect(categorical.kind).toBe("empty");
    if (categorical.kind !== "empty") return;
    expect(categorical.message).toContain("No entity in this view has a value");
  });

  it("relays the server's reason for refusing to colour by a property", () => {
    const legend = buildColorLegendModel({
      selection: { kind: "property", key: "notes" },
      graph: null,
      entityTypes: ["facility"],
      option: {
        key: "notes",
        label: "Notes",
        colorable: false,
        reason: "Notes has 4,213 distinct values.",
      },
    });

    expect(legend.kind).toBe("empty");
    if (legend.kind !== "empty") return;
    expect(legend.message).toBe("Notes has 4,213 distinct values.");
  });
});
