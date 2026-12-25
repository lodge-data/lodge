import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { NetworkGraphLegend } from "./NetworkGraphLegend";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import {
  colorSelectionFromValue,
  colorSelectionValue,
  type ColorPropertyOption,
} from "./types";

const OPTIONS: ColorPropertyOption[] = [
  { key: "tier", label: "Tier", colorable: true },
  {
    key: "capacity_units",
    label: "Capacity units",
    colorable: true,
  },
  {
    key: "notes",
    label: "Notes",
    colorable: false,
    reason: "Notes has 4,213 distinct values.",
  },
];

/** A packed artifact carrying just enough for the legend's resolver. The
 *  empty arrays are not decoration: the legend now reads the colour source the
 *  canvas builds, and that source is built against the artifact's arrays. */
function packedGraph(colorProperty: unknown): PackedNetworkBinaryGraph {
  return {
    colorProperty,
    arrays: {
      nodeColorCode: new Uint8Array(),
      nodeColorValue: new Float32Array(),
      nodeCommunity: new Int32Array(),
      nodeEntityTypeCode: new Uint8Array(),
    },
  } as unknown as PackedNetworkBinaryGraph;
}

function render(props: Partial<Parameters<typeof NetworkGraphLegend>[0]> = {}) {
  return renderToStaticMarkup(
    <NetworkGraphLegend
      selection={{ kind: "entity_type" }}
      onSelectionChange={vi.fn()}
      propertyOptions={OPTIONS}
      graph={null}
      entityTypes={["facility"]}
      typeCounts={{ facility: 79 }}
      communityCount={3}
      showIsolatedNodes={true}
      isolatedNodeCount={7}
      onShowIsolatedNodesChange={vi.fn()}
      showLabels={true}
      onShowLabelsChange={vi.fn()}
      sizeMetric="uniform"
      onSizeMetricChange={vi.fn()}
      {...props}
    />,
  );
}

describe("size by connections toggle", () => {
  function sizeToggle(markup: string): string {
    const match = markup.match(
      /<button[^>]*data-testid="toggle-size-by-connections"[^>]*>.*?<\/button>/,
    );
    expect(match).not.toBeNull();
    return match![0];
  }

  it("is off by default: uniform nodes", () => {
    const toggle = sizeToggle(render());
    expect(toggle).toContain('aria-pressed="false"');
    expect(toggle).toContain("Size by connections");
  });

  it("reads as on when sizing by connections", () => {
    expect(sizeToggle(render({ sizeMetric: "degree" }))).toContain(
      'aria-pressed="true"',
    );
  });

  it("names a metric an agent chose instead of claiming uniform", () => {
    const toggle = sizeToggle(render({ sizeMetric: "pagerank" }));
    expect(toggle).toContain('aria-pressed="true"');
    expect(toggle).toContain("Importance");
  });

  it("renders alone when an embed hides styling but keeps the toggle", () => {
    const markup = render({ showColor: false, showNodeSize: true });
    expect(markup).toContain('data-testid="toggle-size-by-connections"');
    expect(markup).not.toContain('data-testid="color-by-select"');
    expect(markup).not.toContain('data-testid="toggle-show-labels"');
  });

  it("is absent when the host hides it", () => {
    expect(render({ showNodeSize: false })).not.toContain(
      "toggle-size-by-connections",
    );
  });
});

describe("show labels toggle", () => {
  it("reports its state so the control reads as pressed", () => {
    expect(render({ showLabels: true })).toContain('aria-pressed="true"');
    const off = render({ showLabels: false });
    expect(off).toContain("Show labels");
    expect(off).toContain('data-testid="toggle-show-labels"');
  });
});

describe("colour-by selection round trip", () => {
  it("survives the dropdown's string form", () => {
    for (const selection of [
      { kind: "entity_type" },
      { kind: "community" },
      { kind: "property", key: "tier" },
      // A property named after a built-in option must not collide with it.
      { kind: "property", key: "community" },
    ] as const) {
      expect(colorSelectionFromValue(colorSelectionValue(selection))).toEqual(
        selection,
      );
    }
  });
});

describe("NetworkGraphLegend", () => {
  it("offers type and cluster alongside the backend's properties", () => {
    const markup = render();

    expect(markup).toContain("color-by-select");
    expect(markup).toContain(">Type</option>");
    expect(markup).toContain(">Cluster</option>");
    expect(markup).toContain('value="property:tier"');
    expect(markup).toContain('value="property:capacity_units"');
  });

  it("shows a property the server will not pack, disabled and explained", () => {
    const markup = render();

    expect(markup).toContain('value="property:notes"');
    expect(markup).toContain("(cannot be coloured)");
    expect(markup).toContain("disabled");
  });

  it("draws discrete swatches with counts for a categorical property", () => {
    const graph = packedGraph({
      key: "tier",
      kind: "categorical",
      values: ["prime", "tier-2"],
      counts: [31, 22],
      nullCount: 5,
    });

    const markup = render({
      selection: { kind: "property", key: "tier" },
      graph,
    });

    expect(markup).toContain("prime");
    expect(markup).toContain("tier-2");
    expect(markup).toContain("color-legend-no-value");
    expect(markup).not.toContain("color-legend-ramp");
  });

  it("draws a labelled continuous ramp for a numeric property", () => {
    const graph = packedGraph({
      key: "capacity_units",
      kind: "numeric",
      min: 38,
      max: 900,
      nullCount: 5,
    });

    const markup = render({
      selection: { kind: "property", key: "capacity_units" },
      graph,
    });

    expect(markup).toContain("color-legend-ramp");
    expect(markup).toContain("linear-gradient");
    expect(markup).toContain(">38</span>");
    expect(markup).toContain(">900</span>");
    // The unset bucket is named, so a missing capacity cannot read as zero.
    expect(markup).toContain("color-legend-no-value");
    expect(markup).toContain("No value");
  });

  it("does not float over the canvas", () => {
    const markup = render();

    expect(markup).not.toContain("absolute");
    expect(markup).not.toContain("pointer-events-auto");
  });
});

describe("map style entry", () => {
  it("offers the map style dialog only when the pane has cartography to choose", () => {
    expect(render()).not.toContain('data-testid="open-map-style"');
    expect(render({ onOpenMapStyle: vi.fn() })).toContain('data-testid="open-map-style"');
  });
});
