import { describe, expect, it } from "vitest";
import { sourceText } from "@/lib/i18n";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import {
  buildGeoEvidenceArcs,
  createGeoEvidenceLayers,
  geoEvidenceLegend,
  MODEL_INFERRED_ARC_LAYER_ID,
  GEO_EVIDENCE_PALETTE,
  MODEL_INFERRED_LABEL,
  SOURCE_BACKED_ARC_LAYER_ID,
  SOURCE_BACKED_LABEL,
  UNCLASSIFIED_LABEL,
} from "./geoEvidence";

/** Four nodes, three edges: one source-backed, one model-inferred, one whose
 *  endpoints are the same pair as the first (so ordering cannot be inferred
 *  from geometry alone). */
function graphWithEdges(evidence: number[] | null): PackedNetworkBinaryGraph {
  const edgeCount = 3;
  return {
    nodeCount: 4,
    edgeCount,
    meta: {} as PackedNetworkBinaryGraph["meta"],
    entityTypes: ["facility"],
    relationshipTypes: ["supplies"],
    interactionReady: true,
    coordinateSpace: "lnglat",
    arrays: {
      nodeX: new Float32Array(4),
      nodeY: new Float32Array(4),
      // No elevation for any node, which is what a project whose ground has
      // never been sampled decodes to.
      nodeZ: new Float32Array(0),
      nodeXLow: new Float32Array(4),
      nodeYLow: new Float32Array(4),
      nodeDegree: new Uint8Array(4),
      nodePagerank: new Float32Array(4),
      nodeBetweenness: new Float32Array(4),
      nodeCommunity: new Int16Array(4),
      nodeLodRank: new Uint32Array(4),
      nodeMentionCount: new Uint8Array(4),
      nodeSourceDocumentCount: new Uint8Array(4),
      nodeColorCode: new Uint8Array(0),
      nodeColorValue: new Float32Array(0),
      nodeEntityTypeCode: new Uint8Array(4),
      nodeValidFrom: new Float64Array(0),
      nodeValidTo: new Float64Array(0),
      edgeSourceIndex: new Uint32Array([0, 1, 2]),
      edgeTargetIndex: new Uint32Array([1, 2, 3]),
      edgeLodRank: new Uint32Array([0, 1, 2]),
      edgeSourceCommunity: new Int16Array(edgeCount),
      edgeTargetCommunity: new Int16Array(edgeCount),
      edgeRelationshipTypeCode: new Uint8Array(edgeCount),
      edgeIntraCommunity: new Uint8Array(edgeCount),
      edgeValidFrom: new Float64Array(edgeCount),
      edgeValidTo: new Float64Array(edgeCount),
      edgeEvidenceClass: evidence
        ? Uint8Array.from(evidence)
        : new Uint8Array(0),
    },
    nodeIdAt: (index) => `node-${index}`,
    nodeIndexOf: () => undefined,
    nodeLabelAt: (index) => `Node ${index}`,
    entityTypeAt: () => "facility",
    edgeIdAt: (index) => String(index),
  };
}

const positions = Float64Array.from([
  -89.4, 43.07, 0, -87.62, 41.88, 0, -83.05, 42.33, 0, -80.19, 25.76, 0,
]);

describe("buildGeoEvidenceArcs", () => {
  it("splits edges by evidence class and keeps their graph indices", () => {
    const arcs = buildGeoEvidenceArcs({
      graph: graphWithEdges([1, 0, 1]),
      nodePositions: positions,
    });
    expect(arcs.evidenceDisclosed).toBe(true);
    expect(Array.from(arcs.sourceBacked.edgeIndices)).toEqual([0, 2]);
    expect(Array.from(arcs.modelInferred.edgeIndices)).toEqual([1]);
    expect(arcs.unclassified.length).toBe(0);
  });

  it("carries full-precision endpoints into the arc buffers", () => {
    const arcs = buildGeoEvidenceArcs({
      graph: graphWithEdges([1, 0, 1]),
      nodePositions: positions,
    });
    expect(arcs.sourceBacked.sourcePositions).toBeInstanceOf(Float64Array);
    expect(arcs.sourceBacked.sourcePositions[0]).toBeCloseTo(-89.4, 12);
    expect(arcs.sourceBacked.targetPositions[1]).toBeCloseTo(41.88, 12);
  });

  it("treats a missing evidence array as undisclosed, never as all-inferred", () => {
    const arcs = buildGeoEvidenceArcs({
      graph: graphWithEdges(null),
      nodePositions: positions,
    });
    expect(arcs.evidenceDisclosed).toBe(false);
    expect(arcs.modelInferred.length).toBe(0);
    expect(arcs.sourceBacked.length).toBe(0);
    expect(arcs.unclassified.length).toBe(3);
  });

  it("allocates each bucket at exactly its edge count", () => {
    const arcs = buildGeoEvidenceArcs({
      graph: graphWithEdges([1, 0, 1]),
      nodePositions: positions,
    });
    // The buffers are counted before they are filled, so there is no slack to
    // trim and no growable intermediate to copy out of.
    expect(arcs.sourceBacked.sourcePositions).toHaveLength(2 * 3);
    expect(arcs.sourceBacked.targetPositions).toHaveLength(2 * 3);
    expect(arcs.sourceBacked.edgeIndices).toHaveLength(2);
    expect(arcs.modelInferred.sourcePositions).toHaveLength(1 * 3);
    expect(arcs.unclassified.sourcePositions).toHaveLength(0);
  });

  it("honours the visible-edge mask", () => {
    const arcs = buildGeoEvidenceArcs({
      graph: graphWithEdges([1, 0, 1]),
      nodePositions: positions,
      visibleEdges: Uint8Array.from([1, 0, 0]),
    });
    expect(Array.from(arcs.sourceBacked.edgeIndices)).toEqual([0]);
    expect(arcs.modelInferred.length).toBe(0);
  });
});

describe("createGeoEvidenceLayers", () => {
  /** WCAG relative luminance of a colour, 0-1. */
  function relativeLuminance([red, green, blue]: [
    number,
    number,
    number,
    number,
  ]): number {
    const channel = (value: number) => {
      const scaled = value / 255;
      return scaled <= 0.04045
        ? scaled / 12.92
        : Math.pow((scaled + 0.055) / 1.055, 2.4);
    };
    return (
      0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)
    );
  }

  /**
   * The ground an arc is drawn over, per theme.
   *
   * Stated here rather than read out of a palette this repo owns, because it
   * does not own one any more: the basemap is a published cartographic style
   * drawn by MapLibre, so there is no exported constant that IS the colour
   * under the arcs. These two are the land fill each theme's style settles on,
   * and they are what the palette below has to survive. Land rather than
   * water: an arc crosses far more of one than the other, and the quieter
   * surface is the one worth holding the palette to.
   */
  const REFERENCE_GROUND: Record<
    "light" | "dark",
    [number, number, number, number]
  > = {
    dark: [21, 27, 40, 255],
    light: [240, 241, 245, 255],
  };

  /** Contrast ratio of an arc against the basemap land it is drawn over.
   *  See ``REFERENCE_GROUND`` for what "the basemap" means here. */
  function contrast(
    color: [number, number, number, number],
    theme: "light" | "dark",
  ): number {
    const arc = relativeLuminance(color);
    const plate = relativeLuminance(REFERENCE_GROUND[theme]);
    const [lighter, darker] = arc > plate ? [arc, plate] : [plate, arc];
    return (lighter + 0.05) / (darker + 0.05);
  }

  it.each(["dark", "light"] as const)(
    "draws the model's guess at least as loudly as the sourced fact, in the %s theme",
    (theme) => {
      // The point of the whole evidence split. On a readiness map the uncertain
      // link is the one an analyst has to go and check, so it may not be the
      // quieter of the two: it was a 150-alpha violet hairline against a
      // 215-alpha cyan, which over a basemap read as "there is nothing there".
      //
      // Stated as contrast against the theme's own basemap rather than as raw
      // luminance, because "loud" is a claim about the surface underneath: the
      // amber that shouts over a night map is the one that has to be a deep
      // amber over paper.
      const palette = GEO_EVIDENCE_PALETTE[theme];
      expect(palette.modelInferred[3]).toBeGreaterThanOrEqual(
        palette.sourceBacked[3],
      );
      expect(contrast(palette.modelInferred, theme)).toBeGreaterThanOrEqual(
        contrast(palette.sourceBacked, theme) * 0.9,
      );
      // And it is legible in the first place, not merely louder than a link
      // that is itself invisible.
      expect(contrast(palette.modelInferred, theme)).toBeGreaterThanOrEqual(3);
      expect(contrast(palette.sourceBacked, theme)).toBeGreaterThanOrEqual(3);
    },
  );

  it("draws the guess at least as wide as the fact", () => {
    const layers = createGeoEvidenceLayers({
      theme: "dark",
      arcs: buildGeoEvidenceArcs({
        graph: graphWithEdges([1, 0, 1]),
        nodePositions: positions,
      }),
    });
    const byId = new Map(layers.map((layer) => [layer.id, layer]));
    const inferred = byId.get(MODEL_INFERRED_ARC_LAYER_ID);
    const sourced = byId.get(SOURCE_BACKED_ARC_LAYER_ID);
    expect(inferred?.props.getWidth).toBeGreaterThanOrEqual(
      sourced?.props.getWidth as number,
    );
  });

  it("keeps geometry as the primary carrier, not colour", () => {
    const layers = createGeoEvidenceLayers({
      theme: "dark",
      arcs: buildGeoEvidenceArcs({
        graph: graphWithEdges([1, 0, 1]),
        nodePositions: positions,
      }),
    });
    const byId = new Map(layers.map((layer) => [layer.id, layer]));
    // A viewer who cannot separate amber from cyan still separates a taut
    // segment from a bowed one.
    expect(byId.get(SOURCE_BACKED_ARC_LAYER_ID)?.props.getTilt).toBe(0);
    expect(
      byId.get(MODEL_INFERRED_ARC_LAYER_ID)?.props.getTilt as number,
    ).toBeGreaterThan(0);
  });
});

describe("geoEvidenceLegend", () => {
  it("names both classes and the shape that carries them", () => {
    const legend = geoEvidenceLegend(
      buildGeoEvidenceArcs({
        graph: graphWithEdges([1, 0, 1]),
        nodePositions: positions,
      }),
      "dark",
    );
    expect(legend.map((row) => row.label)).toEqual([
      sourceText(SOURCE_BACKED_LABEL),
      sourceText(MODEL_INFERRED_LABEL),
    ]);
    // The shapes must differ, or the legend is teaching a colour-only
    // encoding that the renderer does not use.
    expect(legend[0].shapeLabel).not.toEqual(legend[1].shapeLabel);
    expect(legend[0].count).toBe(2);
    expect(legend[1].count).toBe(1);
  });

  it("says evidence is undisclosed rather than claiming everything is sourced", () => {
    const legend = geoEvidenceLegend(
      buildGeoEvidenceArcs({
        graph: graphWithEdges(null),
        nodePositions: positions,
      }),
      "light",
    );
    expect(legend).toHaveLength(1);
    expect(legend[0].label).toBe(sourceText(UNCLASSIFIED_LABEL));
  });
});
