import { describe, expect, it } from "vitest";

import {
  isNodeSize,
  nodeSizeFromSizeMetric,
  restoredSizeMetric,
  sizeMetricFromCommand,
  sizeMetricFromNodeSize,
} from "./nodeSize";
import type { SizeMetric } from "./types";
import { sizeCommandRefusal } from "./usePaneNodeSize";

describe("node size vocabulary", () => {
  it("spells connections as the degree metric and back", () => {
    expect(sizeMetricFromNodeSize("connections")).toBe("degree");
    expect(nodeSizeFromSizeMetric("degree")).toBe("connections");
    expect(sizeMetricFromNodeSize("uniform")).toBe("uniform");
    expect(nodeSizeFromSizeMetric("pagerank")).toBe("pagerank");
  });

  it("rejects values outside the vocabulary", () => {
    expect(isNodeSize("connections")).toBe(true);
    expect(isNodeSize("degree")).toBe(false);
    expect(isNodeSize("huge")).toBe(false);
    expect(isNodeSize(null)).toBe(false);
  });

  it("reads a command's size: node_size, legacy size_metric, or nothing", () => {
    expect(sizeMetricFromCommand({ node_size: "connections" })).toBe("degree");
    expect(sizeMetricFromCommand({ node_size: "huge" })).toBe("invalid");
    // The legacy spelling still reaches the pane; node_size wins over it.
    expect(sizeMetricFromCommand({ size_metric: "degree" })).toBe("degree");
    expect(sizeMetricFromCommand({ size_metric: "connections" })).toBeNull();
    expect(
      sizeMetricFromCommand({ node_size: "uniform", size_metric: "degree" }),
    ).toBe("uniform");
    expect(sizeMetricFromCommand({ entity_types: [] })).toBeNull();
  });
});

describe("restoredSizeMetric", () => {
  it("is null (uniform) for a pane that never chose", () => {
    expect(restoredSizeMetric(null)).toBeNull();
    expect(restoredSizeMetric({})).toBeNull();
  });

  it("restores node_size as saved", () => {
    expect(restoredSizeMetric({ node_size: "connections" })).toBe("degree");
    expect(restoredSizeMetric({ node_size: "pagerank" })).toBe("pagerank");
  });

  it("reads the old pagerank default as never chosen", () => {
    expect(restoredSizeMetric({ size_metric: "pagerank" })).toBeNull();
  });

  it("keeps an explicit legacy choice, and node_size wins over it", () => {
    expect(restoredSizeMetric({ size_metric: "degree" })).toBe("degree");
    expect(
      restoredSizeMetric({ node_size: "uniform", size_metric: "degree" }),
    ).toBe("uniform");
  });
});

describe("sizeCommandRefusal", () => {
  const MAPPING: readonly SizeMetric[] = ["uniform", "degree"];

  it("refuses a value outside the vocabulary everywhere", () => {
    expect(sizeCommandRefusal({ node_size: "huge" }, null)).toBe("invalid");
  });

  it("refuses a metric the pane cannot draw instead of drawing uniform", () => {
    expect(sizeCommandRefusal({ node_size: "pagerank" }, MAPPING)).toBe(
      "unsupported",
    );
    expect(
      sizeCommandRefusal({ node_size: "connections" }, MAPPING),
    ).toBeNull();
    expect(sizeCommandRefusal({ node_size: "pagerank" }, null)).toBeNull();
    expect(sizeCommandRefusal({ shape_mode: "none" }, MAPPING)).toBeNull();
  });
});
