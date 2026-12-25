/**
 * Label legibility over a basemap.
 *
 * The projection pane draws its labels on black, where a translucent white is
 * plenty. This pane draws them on terrain, and the same translucent white over
 * water, over paper and over a dense interchange reads as three different
 * colours. These pin the two properties that make a facility name readable
 * anywhere on a map: opaque ink, and a halo wide enough that every glyph
 * carries its own background with it.
 */

import { describe, expect, it } from "vitest";

import {
  LABEL_LINE_HEIGHT,
  labelWidthEm,
} from "@lodge-labs/gpu-graph";

import {
  buildGeoLabels,
  createGeoLabelLayer,
  createGeoNodeLayer,
  GEO_AMBIENT_LABEL_BUDGET,
  GEO_LABEL_FONT_SIZE,
  GEO_LABEL_MAX_GLYPHS,
  GEO_PINNED_LABEL_BUDGET,
  type GeoLabelDatum,
} from "./geoNodeLayers";
import type { GeoScene } from "./geoScene";

/** A scene carrying only the fields buildGeoLabels reads. */
function sceneWithNodes(
  nodes: readonly {
    id: string;
    label: string;
    radius: number;
    degree?: number;
  }[],
): GeoScene {
  const byId = new Map(nodes.map((node, index) => [node.id, index]));
  return {
    nodeCount: nodes.length,
    nodePositions: new Float64Array(nodes.length * 3),
    nodeRadii: Float32Array.from(nodes.map((node) => node.radius)),
    nodeMarkRadii: Float32Array.from(nodes.map((node) => node.radius)),
    nodeDegree: Uint32Array.from(nodes.map((node) => node.degree ?? node.radius)),
    getNodeId: (index: number) => nodes[index]!.id,
    getNodeIndexById: (id: string) => byId.get(id),
    getNodeLabel: (index: number) => nodes[index]!.label,
  } as unknown as GeoScene;
}

const LABEL: GeoLabelDatum = {
  id: "facility-1",
  nodeIndex: 0,
  label: "Wichita Structures Facility",
  position: [-97.3, 37.7, 0],
  offset: [0, 12],
  box: { width: 120, height: GEO_LABEL_FONT_SIZE },
  rank: { tier: "ambient", degree: 3, radius: 8 },
};

describe("createGeoLabelLayer", () => {
  it.each(["dark", "light"] as const)(
    "draws opaque ink on a stable nameplate in the %s theme",
    (theme) => {
      const layer = createGeoLabelLayer([LABEL], theme);
      expect(layer.props.data).toEqual([LABEL]);
      const ink = layer.props.getColor as [number, number, number, number];
      expect(ink[3]).toBe(255);
      expect(layer.props.background).toBe(true);
      expect(layer.props.getBackgroundColor).toEqual([15, 23, 42, 238]);
      expect(layer.props.backgroundPadding).toEqual([5, 3]);
      expect(layer.props.outlineWidth).toBe(0);
    },
  );

  it("uses a clean sans face without the former oversized hollow outline", () => {
    const layer = createGeoLabelLayer([LABEL], "dark");
    expect(layer.props.fontFamily).toContain("ui-sans-serif");
    expect(layer.props.outlineWidth).toBeLessThan(3);
  });
});

/**
 * Overlap is a screen-space question, and a count cap cannot answer it.
 *
 * The pane drew every label it was handed, so a metro's worth of long facility
 * names landed on the same few hundred pixels and composited into a solid
 * block that hid both the names and the map beneath them. Lowering the cap
 * only trades an unreadable map for an uninformative one, because the same
 * label set is comfortable zoomed in and impossible zoomed out.
 */
describe("label candidates", () => {
  /**
   * The declutter pass measures boxes from these four. It cannot see the
   * layer, so if the layer ever renders at some other size, family, leading
   * or anchor, the boxes describe glyphs nobody draws -- names vanish, or the
   * smear returns -- and nothing else would fail. Three of the four were
   * deck.gl defaults the layer used to inherit, which a minor version bump
   * could have changed with no diff in this repo. These are the only
   * mechanism that turns that coupling into a build failure.
   */
  it.each([
    ["getSize", GEO_LABEL_FONT_SIZE],
    ["fontFamily", "Inter, ui-sans-serif, system-ui, sans-serif"],
    ["lineHeight", LABEL_LINE_HEIGHT],
    ["getTextAnchor", "middle"],
    ["getAlignmentBaseline", "top"],
  ])("pins %s, which the declutter boxes assume", (prop, expected) => {
    const layer = createGeoLabelLayer([LABEL], "dark");
    expect(layer.props[prop as keyof typeof layer.props]).toBe(expected);
  });

  it("draws exactly what it is handed, deciding no overlap itself", () => {
    // Overlap depends on the camera and this layer must not, or a drag would
    // re-upload every glyph it owns on every frame.
    const layer = createGeoLabelLayer([LABEL], "dark");
    expect(layer.props.data).toEqual([LABEL]);
  });

  it("suppresses the ambient pass for a map that is not drawing every entity", () => {
    // Under a cluster map most of these entities are inside a bubble. An
    // ambient top-K would scatter names for entities the map is deliberately
    // not drawing, each one pointing at a bubble that stands for thousands.
    const scene = sceneWithNodes([
      { id: "clustered-a", label: "Clustered A", radius: 12, degree: 40 },
      { id: "clustered-b", label: "Clustered B", radius: 11, degree: 30 },
      { id: "alone", label: "Lone Depot", radius: 4, degree: 1 },
    ]);

    const labels = buildGeoLabels({
      scene,
      priorityIds: ["alone"],
      includeAmbient: false,
    });

    expect(labels.map((label) => label.id)).toEqual(["alone"]);
  });

  it("still names what an operator pointed at when the ambient pass is off", () => {
    // Aggregating may never swallow the selection: a cited node has to keep
    // its name in every mode.
    const scene = sceneWithNodes([
      { id: "picked", label: "Picked Facility", radius: 5, degree: 2 },
      { id: "other", label: "Other Facility", radius: 9, degree: 9 },
    ]);

    const labels = buildGeoLabels({
      scene,
      pinnedIds: ["picked"],
      includeAmbient: false,
    });

    expect(labels.map((label) => label.id)).toEqual(["picked"]);
    expect(labels[0]?.rank.tier).toBe("pinned");
  });

  it("pins a selected label above a larger neighbour", () => {
    // The one label an operator explicitly asked for cannot be the one the
    // filter discards, however prominent whatever it overlaps happens to be.
    const scene = sceneWithNodes([
      { id: "tiny", label: "Tiny Co-op", radius: 1 },
      { id: "huge", label: "Huge Terminal", radius: 9999 },
    ]);

    const labels = buildGeoLabels({ scene, pinnedIds: ["tiny"] });
    const tiny = labels.find((l) => l.id === "tiny");
    const huge = labels.find((l) => l.id === "huge");

    expect(tiny).toBeDefined();
    expect(tiny!.rank.tier).toBe("pinned");
    expect(huge!.rank.tier).toBe("ambient");
  });

  it("ranks the focused neighbourhood above ambient but below the selection", () => {
    // Neighbours must outrank a merely-large facility, yet stay droppable:
    // focusing a hub can prioritise hundreds of nodes, and drawing all of
    // them unconditionally is the block this pass exists to prevent.
    const scene = sceneWithNodes([
      { id: "picked", label: "Picked Site", radius: 1 },
      { id: "near", label: "Neighbour Site", radius: 1 },
      { id: "huge", label: "Huge Terminal", radius: 9999 },
    ]);

    const labels = buildGeoLabels({
      scene,
      pinnedIds: ["picked"],
      priorityIds: ["near"],
    });
    const tierOf = (id: string) => labels.find((l) => l.id === id)!.rank.tier;

    expect(tierOf("picked")).toBe("pinned");
    expect(tierOf("near")).toBe("priority");
    expect(tierOf("huge")).toBe("ambient");
    // And the order they are handed to the declutter pass follows the tiers,
    // so the huge-but-unrelated facility cannot displace the neighbourhood.
    expect(labels.map((l) => l.id)).toEqual(["picked", "near", "huge"]);
  });

  it("pins a node that is both selected and a neighbour", () => {
    // Offered under both tiers, it must keep the higher one, or clicking a
    // node inside its own neighbourhood would demote it.
    const scene = sceneWithNodes([{ id: "both", label: "Both Ways", radius: 3 }]);

    const labels = buildGeoLabels({
      scene,
      pinnedIds: ["both"],
      priorityIds: ["both"],
    });

    expect(labels).toHaveLength(1);
    expect(labels[0]!.rank.tier).toBe("pinned");
  });

  it("hands the declutter pass a priority-ordered list", () => {
    // The pass places greedily and does not sort: the key cannot change with
    // the camera, so sorting here runs once per selection instead of once per
    // zoom frame. If this order breaks, decluttering silently keeps the wrong
    // labels rather than failing.
    const scene = sceneWithNodes([
      { id: "small", label: "Small Depot", radius: 2 },
      { id: "large", label: "Large Depot", radius: 80 },
      { id: "middle", label: "Middle Depot", radius: 30 },
    ]);

    const labels = buildGeoLabels({ scene });

    expect(labels.map((l) => l.id)).toEqual(["large", "middle", "small"]);
  });

  it("carries the node index, so the focus split needs no id lookup", () => {
    const scene = sceneWithNodes([
      { id: "first", label: "First Site", radius: 5 },
      { id: "second", label: "Second Site", radius: 9 },
    ]);

    for (const label of buildGeoLabels({ scene })) {
      expect(scene.getNodeId(label.nodeIndex)).toBe(label.id);
    }
  });

  it("bounds the pinned set, because pinning skips the overlap test", () => {
    // Region select puts its whole result into the overlay set -- capped
    // server-side at a hundred thousand. Unbounded, every one of those would
    // be drawn unconditionally and every ambient candidate would scan every
    // one of their boxes, which is both the original smear and a stall.
    const scene = sceneWithNodes(
      Array.from({ length: 5_000 }, (_, i) => ({
        id: `site-${i}`,
        label: `Facility ${i}`,
        radius: i + 1,
      })),
    );

    const labels = buildGeoLabels({
      scene,
      pinnedIds: Array.from({ length: 5_000 }, (_, i) => `site-${i}`),
    });
    const pinnedCount = labels.filter((l) => l.rank.tier === "pinned").length;

    expect(pinnedCount).toBe(GEO_PINNED_LABEL_BUDGET);
    // The largest survive, so which ones are named does not depend on the
    // order the overlay set happened to arrive in.
    expect(labels[0]!.id).toBe("site-4999");
  });

  it("keeps every pinned label when the selection is small", () => {
    const scene = sceneWithNodes([
      { id: "a", label: "Alpha Depot", radius: 4 },
      { id: "b", label: "Beta Depot", radius: 7 },
    ]);

    const labels = buildGeoLabels({ scene, pinnedIds: ["a", "b"] });

    expect(labels.filter((l) => l.rank.tier === "pinned")).toHaveLength(2);
  });

  it("ellipsizes a name too long to draw, and measures what it drew", () => {
    // A canonical name runs to 512 characters. Drawn in full that is thousands
    // of pixels of text across the viewport, and it feeds a font atlas that
    // only ever grows. Display only -- the entity keeps its full name.
    const scene = sceneWithNodes([
      { id: "long", label: "M".repeat(400), radius: 5 },
    ]);

    const [label] = buildGeoLabels({ scene });

    expect(Array.from(label!.label)).toHaveLength(GEO_LABEL_MAX_GLYPHS);
    expect(label!.label.endsWith("…")).toBe(true);
    expect(label!.box.width).toBeGreaterThan(
      labelWidthEm(label!.label) * GEO_LABEL_FONT_SIZE,
    );
  });

  it("measures full-width and astral text by codepoint, not code unit", () => {
    // Monaco has no CJK coverage, so those glyphs fall back to a full-width
    // face; measuring them at Monaco's advance under-reserves their box by a
    // third and puts the smear back for those tenants. And an emoji is two
    // UTF-16 code units, so a length-based measure would double-count it.
    expect(labelWidthEm("ABCD")).toBeCloseTo(4 * 0.6);
    expect(labelWidthEm("東京配送センター")).toBeCloseTo(8);
    expect(labelWidthEm("🚚")).toBeCloseTo(1);
  });

  it("offers more candidates than a single screen can hold", () => {
    // The budget bounds glyph work, not what is drawn. Sized to one screen it
    // would cap what zooming in can ever reveal, which is the payoff for
    // filtering on overlap rather than on a count.
    expect(GEO_AMBIENT_LABEL_BUDGET).toBeGreaterThan(100);
  });
});

describe("depth stance under a pitched camera", () => {
  // The bug these exist for: billboarding every mark, without also telling it
  // to ignore depth, drew each facility as a DOME. A billboarded disc is a
  // camera-facing quad centred on the ground plane, the basemap writes depth
  // into that plane, so under pitch the lower half of every disc failed the
  // depth test and was clipped away along its horizontal diameter.
  //
  // Billboarding is what CREATES that conflict, so the two properties are one
  // decision and are pinned together rather than separately.
  const OVER_THE_GROUND = {
    depthCompare: "always",
    depthWriteEnabled: false,
  };

  const scene = sceneWithNodes([
    { id: "a", label: "Site A", radius: 8, degree: 4 },
  ]);

  it("draws facility dots over the ground rather than into it", () => {
    const layer = createGeoNodeLayer({ scene });
    expect(layer.props.billboard).toBe(true);
    expect(layer.props.parameters).toMatchObject(OVER_THE_GROUND);
  });

  it("scales the baked radii by the caller's factor without a pixel floor", () => {
    const layer = createGeoNodeLayer({ scene, radiusScale: 0.4 });
    expect(layer.props.radiusScale).toBe(0.4);
    // A radiusMinPixels floor would turn hidden nodes (baked radius 0) into
    // invisible pick targets; the scaled baked minimum is the real floor.
    expect(layer.props.radiusMinPixels).toBe(0);
    expect(createGeoNodeLayer({ scene }).props.radiusScale).toBe(1);
  });


  it("draws names over the ground", () => {
    const layer = createGeoLabelLayer([LABEL], "dark");
    expect(layer.props.billboard).toBe(true);
    expect(layer.props.parameters).toMatchObject(OVER_THE_GROUND);
  });
});
