import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { NO_VALUE_COLOR, rampColorAt } from "@lodge-labs/gpu-graph";
import type {
  PackedColorProperty,
  PackedNetworkBinaryGraph,
} from "./network-binary-format";
import { buildNodeColorSource, paletteColorAt } from "./nodeColorSource";
import { useGraphVisualProps } from "./useGraphVisualProps";
import type { GraphNode } from "./types";

function graph(
  overrides: {
    colorProperty?: PackedColorProperty;
    nodeColorCode?: Uint8Array;
    nodeColorValue?: Float32Array;
  } = {},
): PackedNetworkBinaryGraph {
  return {
    nodeCount: 3,
    edgeCount: 0,
    meta: {} as PackedNetworkBinaryGraph["meta"],
    entityTypes: ["facility", "program"],
    relationshipTypes: [],
    interactionReady: true,
    coordinateSpace: "lnglat",
    ...(overrides.colorProperty
      ? { colorProperty: overrides.colorProperty }
      : {}),
    arrays: {
      nodeEntityTypeCode: new Uint8Array([0, 1, 0]),
      nodeCommunity: new Int16Array([-1, 2, 0]),
      nodeColorCode: overrides.nodeColorCode ?? new Uint8Array(0),
      nodeColorValue: overrides.nodeColorValue ?? new Float32Array(0),
    } as unknown as PackedNetworkBinaryGraph["arrays"],
    nodeIdAt: (index) => String(index),
    nodeIndexOf: () => undefined,
    nodeLabelAt: (index) => String(index),
    entityTypeAt: () => "facility",
    edgeIdAt: (index) => String(index),
  };
}

describe("buildNodeColorSource", () => {
  it("applies declared colors to unpacked graph nodes", () => {
    function Probe() {
      const { applyVisualProps } = useGraphVisualProps(new Map([["facility", "#1267ab"]]));
      const node = {
        id: "a", entity_type: "facility", metrics: { degree: 1, pagerank: 0, betweenness: 0, community: 0 },
      } as GraphNode;
      return createElement("span", { "data-color": applyVisualProps([node], "uniform", "entity_type")[0].color });
    }
    expect(renderToStaticMarkup(createElement(Probe))).toContain('data-color="#1267ab"');
  });

  it("uses declared type colors and keeps palette fallback for missing or invalid values", () => {
    const declared = new Map([["facility", "#1267ab"], ["program", "#12zzzz"]]);
    const source = buildNodeColorSource(graph(), { kind: "entity_type" }, declared);
    expect(source.colorAt(0)).toEqual([18, 103, 171, 255]);
    expect(source.colorAt(1)).toEqual(paletteColorAt(1));
    const pending = buildNodeColorSource(graph(), { kind: "property", key: "missing" }, declared);
    expect(pending.colorAt(0)).toEqual([18, 103, 171, 255]);
    const community = buildNodeColorSource(graph(), { kind: "community" }, declared);
    expect(community.colorAt(0)).toEqual(paletteColorAt(0));
  });

  it("colours by entity type from the packed type codes", () => {
    const source = buildNodeColorSource(graph(), { kind: "entity_type" });

    expect(source.degraded).toBeNull();
    expect(source.colorAt(0)).toEqual(paletteColorAt(0));
    expect(source.colorAt(1)).toEqual(paletteColorAt(1));
  });

  it("clamps an unassigned community to the first palette slot", () => {
    const source = buildNodeColorSource(graph(), { kind: "community" });

    // -1 is "unassigned"; a negative modulo would index off the palette.
    expect(source.colorAt(0)).toEqual(paletteColorAt(0));
    expect(source.colorAt(1)).toEqual(paletteColorAt(2));
  });

  it("falls back to entity type while the chosen property has not arrived", () => {
    const source = buildNodeColorSource(graph(), {
      kind: "property",
      key: "tier",
    });

    expect(source.degraded).toBe("pending");
    // No packed table to key a legend off either, which is what stops a
    // swatch naming a value while the canvas is still drawing entity types.
    expect(source.packed).toBeNull();
    expect(source.colorAt(1)).toEqual(paletteColorAt(1));
  });

  it("falls back when the artifact carries a DIFFERENT property", () => {
    const source = buildNodeColorSource(
      graph({
        colorProperty: {
          key: "segment",
          kind: "categorical",
          values: ["ports"],
          counts: [3],
          nullCount: 0,
      overflowValueCount: 0,
      overflowBucketCount: 0,
        },
        nodeColorCode: new Uint8Array([1, 1, 1]),
      }),
      { kind: "property", key: "tier" },
    );

    expect(source.degraded).toBe("pending");
    expect(source.colorAt(0)).toEqual(paletteColorAt(0));
  });

  it("maps categorical codes one-based and reserves zero for no value", () => {
    const source = buildNodeColorSource(
      graph({
        colorProperty: {
          key: "tier",
          kind: "categorical",
          values: ["prime", "tier-2"],
          counts: [1, 1],
          nullCount: 1,
      overflowValueCount: 0,
      overflowBucketCount: 0,
        },
        nodeColorCode: new Uint8Array([1, 2, 0]),
      }),
      { kind: "property", key: "tier" },
    );

    expect(source.colorAt(0)).toEqual(paletteColorAt(0));
    expect(source.colorAt(1)).toEqual(paletteColorAt(1));
    expect(source.colorAt(2)).toEqual([...NO_VALUE_COLOR]);
  });

  it("treats a code past the dictionary as no value rather than inventing one", () => {
    const source = buildNodeColorSource(
      graph({
        colorProperty: {
          key: "tier",
          kind: "categorical",
          values: ["prime"],
          counts: [1],
          nullCount: 0,
      overflowValueCount: 0,
      overflowBucketCount: 0,
        },
        nodeColorCode: new Uint8Array([1, 9, 0]),
      }),
      { kind: "property", key: "tier" },
    );

    expect(source.colorAt(1)).toEqual([...NO_VALUE_COLOR]);
  });

  it("ramps numeric values across the packed domain", () => {
    const source = buildNodeColorSource(
      graph({
        colorProperty: {
          key: "capacity_units",
          kind: "numeric",
          min: 0,
          max: 100,
          nullCount: 1,
        },
        nodeColorValue: new Float32Array([0, 100, Number.NaN]),
      }),
      { kind: "property", key: "capacity_units" },
    );

    expect(source.colorAt(0)).toEqual(rampColorAt(0));
    expect(source.colorAt(1)).toEqual(rampColorAt(1));
    // An unset capacity must never read as the bottom of the ramp.
    expect(source.colorAt(2)).toEqual([...NO_VALUE_COLOR]);
    expect(source.colorAt(2)).not.toEqual(rampColorAt(0));
  });

  it("colours everything as no value when the numeric domain is empty", () => {
    const source = buildNodeColorSource(
      graph({
        colorProperty: {
          key: "capacity_units",
          kind: "numeric",
          min: null,
          max: null,
          nullCount: 3,
        },
        nodeColorValue: new Float32Array([Number.NaN, Number.NaN, Number.NaN]),
      }),
      { kind: "property", key: "capacity_units" },
    );

    expect(source.degraded).toBeNull();
    expect(source.colorAt(0)).toEqual([...NO_VALUE_COLOR]);
  });
  it("allocates nothing per node: the tuples are shared", () => {
    // Both scene builders copy the four channels into a Uint8ClampedArray, and
    // a rebuild happens on every filter, spotlight or metric change. Returning
    // a fresh array per node was 200k allocations per rebuild at a full
    // window, so the identity of the returned tuple is the contract.
    const numeric = buildNodeColorSource(
      graph({
        colorProperty: {
          key: "capacity_units",
          kind: "numeric",
          min: 0,
          max: 100,
          nullCount: 1,
        },
        nodeColorValue: new Float32Array([50, 50, Number.NaN]),
      }),
      { kind: "property", key: "capacity_units" },
    );

    expect(numeric.colorAt(0)).toBe(numeric.colorAt(1));
    expect(numeric.colorAt(2)).toBe(numeric.colorAt(2));

    const byType = buildNodeColorSource(graph(), { kind: "entity_type" });
    expect(byType.colorAt(0)).toBe(byType.colorAt(2));
  });

  it("samples the ramp finely enough to be the colour that is drawn", () => {
    // The LUT quantises the ramp into 256 samples. The buffers are 8-bit, so
    // a visible difference here would mean the legend's gradient and the map
    // disagree about the same value.
    const source = buildNodeColorSource(
      graph({
        colorProperty: {
          key: "capacity_units",
          kind: "numeric",
          min: 0,
          max: 100,
          nullCount: 0,
        },
        nodeColorValue: new Float32Array([37, 62, 88]),
      }),
      { kind: "property", key: "capacity_units" },
    );

    for (const [index, value] of [37, 62, 88].entries()) {
      const exact = rampColorAt(value / 100);
      const drawn = source.colorAt(index);
      for (let channel = 0; channel < 4; channel += 1) {
        expect(Math.abs(drawn[channel] - exact[channel])).toBeLessThanOrEqual(1);
      }
    }
  });
});

describe("categorical overflow buckets", () => {
  it("colours codes past the named dictionary instead of blanking them", async () => {
    const { buildNodeColorSource, paletteColorAt } = await import(
      "./nodeColorSource"
    );
    const graph = {
      colorProperty: {
        key: "high_school",
        kind: "categorical",
        values: ["A", "B"],
        counts: [2, 1],
        nullCount: 0,
        overflowValueCount: 40,
        overflowBucketCount: 191,
      },
      arrays: { nodeColorCode: Uint16Array.from([1, 70, 0, 2 + 191 + 1]) },
    } as never;
    const source = buildNodeColorSource(graph, {
      kind: "property",
      key: "high_school",
    } as never);
    expect(source.colorAt(0)).toEqual(paletteColorAt(0));
    // Overflow bucket code: a real colour, not the no-value grey.
    expect(source.colorAt(1)).toEqual(paletteColorAt(69));
    // Code 0 stays "no value"; a code past named + buckets stays blank too.
    expect(source.colorAt(2)).not.toEqual(paletteColorAt(69));
    expect(source.colorAt(3)).toEqual(source.colorAt(2));
  });
});
