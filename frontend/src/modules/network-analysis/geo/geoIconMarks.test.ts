/**
 * Which marks become icons, and what happens to the discs underneath them.
 *
 * Three failures are covered, and all three render successfully. Drawing an
 * icon for a type that declared none makes an operator's blank field look like
 * missing data. Leaving the disc under the icon draws two marks at one place.
 * And a pick that resolves to a position in the ICON subset rather than to the
 * scene selects a different facility from the one that was clicked, which is
 * the failure this pane exists to avoid.
 */

import { describe, expect, it, vi } from "vitest";

import {
  buildGeoIconMarks,
  createGeoIconBackgroundLayer,
  createGeoIconLayer,
  discDataSuppressingIcons,
  geoIconNamesInUse,
  iconSuppressedIndices,
} from "./geoIconMarks";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import type { GeoIconAtlas } from "./geoIconAtlas";
import { buildGeoFocusNodeData } from "./geoScene";
import type { GeoScene } from "./geoScene";

/** Four nodes: two factories, one warehouse, one type that declares no icon. */
const TYPES = ["factory", "factory", "warehouse", "person"];

function fakeScene(): GeoScene {
  const nodeCount = TYPES.length;
  const nodePositions = new Float64Array([
    -89.4, 43.07, 0, -87.9, 43.03, 0, -88.5, 42.5, 0, -88.1, 43.9, 0,
  ]);
  const nodeRadii = Float32Array.from([5, 6, 7, 8]);
  const nodeLineWidths = Float32Array.from([1, 1, 1, 1]);
  const nodeFillColors = Uint8ClampedArray.from([
    10, 20, 30, 255, 40, 50, 60, 255, 70, 80, 90, 255, 100, 110, 120, 255,
  ]);
  const nodeLineColors = new Uint8ClampedArray(nodeCount * 4);
  return {
    nodeCount,
    nodePositions,
    nodeRadii,
    nodeMarkRadii: Float32Array.from(nodeRadii),
    nodeDegree: new Uint8Array(nodeCount),
    nodeFillColors,
    nodeLineColors,
    nodeLineWidths,
    nodeAttributes: {
      length: nodeCount,
      attributes: {
        getPosition: { value: nodePositions, size: 3 },
        getRadius: { value: nodeRadii, size: 1 },
        getFillColor: { value: nodeFillColors, size: 4 },
        getLineColor: { value: nodeLineColors, size: 4 },
        getLineWidth: { value: nodeLineWidths, size: 1 },
      },
    },
    getNodeEntityType: (index: number) => TYPES[index] ?? "",
    getNodeId: (index: number) => `node-${index}`,
  } as unknown as GeoScene;
}

const ICONS = new Map([
  ["factory", "building-factory"],
  ["warehouse", "building-warehouse"],
]);
const ALL_INDICES = [0, 1, 2, 3];

const ATLAS: GeoIconAtlas = {
  image: {} as HTMLCanvasElement,
  mapping: {},
  width: 96,
  height: 48,
  key: "building-factory building-warehouse",
};

describe("buildGeoIconMarks", () => {
  it("takes only the nodes whose type declares an icon", () => {
    // The type with no icon keeps its disc. An operator who has filled in two
    // of nine types gets icons on two of them, not a guess on the other seven.
    const marks = buildGeoIconMarks({
      scene: fakeScene(),
      iconByType: ICONS,
      indices: ALL_INDICES,
    });
    expect(marks?.length).toBe(3);
    expect(marks?.names).toEqual([
      "building-factory",
      "building-factory",
      "building-warehouse",
    ]);
  });

  it("carries each mark's own fill colour, so the state channel survives", () => {
    // The glyphs are white masks tinted by getColor. If the colour did not
    // come across, the icon would say WHAT a thing is and silently drop what
    // state it is in -- and the state channel is the one that would be missed.
    const marks = buildGeoIconMarks({
      scene: fakeScene(),
      iconByType: ICONS,
      indices: ALL_INDICES,
    });
    expect([...(marks?.colors.slice(0, 4) ?? [])]).toEqual([10, 20, 30, 255]);
    expect([...(marks?.colors.slice(8, 12) ?? [])]).toEqual([70, 80, 90, 255]);
  });

  it("keeps positions at full precision", () => {
    // Float32 would quantize a longitude to about a metre, which puts a mark
    // on the wrong side of the building it names.
    const marks = buildGeoIconMarks({
      scene: fakeScene(),
      iconByType: ICONS,
      indices: ALL_INDICES,
    });
    expect(marks?.positions).toBeInstanceOf(Float64Array);
    expect(marks?.positions[0]).toBe(-89.4);
  });

  it("remembers which SCENE node each mark came from", () => {
    // A pick returns an index into this subset. Without the mapping back, a
    // click on the third icon would select the third entity in the window --
    // a different facility, confidently.
    const marks = buildGeoIconMarks({
      scene: fakeScene(),
      iconByType: ICONS,
      indices: ALL_INDICES,
    });
    expect([...(marks?.sceneIndices ?? [])]).toEqual([0, 1, 2]);
  });

  it("answers null when no type declares an icon, allocating nothing", () => {
    expect(
      buildGeoIconMarks({
        scene: fakeScene(),
        iconByType: new Map(),
        indices: ALL_INDICES,
      }),
    ).toBeNull();
  });

  it("answers null when the declared types are not in this window", () => {
    expect(
      buildGeoIconMarks({
        scene: fakeScene(),
        iconByType: new Map([["vessel", "ship"]]),
        indices: ALL_INDICES,
      }),
    ).toBeNull();
  });

  it("draws only what the caller said is placed", () => {
    // Placement is the scene's decision, not this module's: an unplaced entity
    // has no coordinate and an icon at 0,0 is a claim about the Gulf of Guinea.
    const marks = buildGeoIconMarks({
      scene: fakeScene(),
      iconByType: ICONS,
      indices: [2],
    });
    expect(marks?.length).toBe(1);
    expect(marks?.names).toEqual(["building-warehouse"]);
  });
});

describe("geoIconNamesInUse", () => {
  it("is the distinct set, so the atlas packs types rather than entities", () => {
    const marks = buildGeoIconMarks({
      scene: fakeScene(),
      iconByType: ICONS,
      indices: ALL_INDICES,
    });
    expect(geoIconNamesInUse(marks!)).toEqual([
      "building-factory",
      "building-warehouse",
    ]);
  });
});

describe("discDataSuppressingIcons", () => {
  const scene = fakeScene();
  const marks = buildGeoIconMarks({
    scene,
    iconByType: ICONS,
    indices: ALL_INDICES,
  })!;
  const data = discDataSuppressingIcons(scene, marks);

  it("zeroes the radius of every node an icon is drawing", () => {
    const radii = data.attributes.getRadius.value;
    expect([...radii]).toEqual([0, 0, 0, 8]);
  });

  it("zeroes the line width too, since a stroked zero-radius circle still draws", () => {
    // The subtle half. A radius of zero with a line width leaves a visible dot
    // exactly where the icon is, which is the artifact this exists to remove.
    expect([...data.attributes.getLineWidth.value]).toEqual([0, 0, 0, 1]);
  });

  it("reuses the buffers it does not change, by reference", () => {
    // A 200k-node window must not re-gather positions and colours it already
    // has; only the two arrays that change are copied.
    expect(data.attributes.getPosition.value).toBe(scene.nodePositions);
    expect(data.attributes.getFillColor.value).toBe(scene.nodeFillColors);
  });

  it("leaves the scene's own buffers untouched", () => {
    // The scene is shared with every other consumer -- labels, clusters,
    // emphasis. Mutating its radii here would shrink the discs everywhere.
    expect([...scene.nodeRadii]).toEqual([5, 6, 7, 8]);
  });
});

describe("createGeoIconLayer", () => {
  const scene = fakeScene();
  const marks = buildGeoIconMarks({
    scene,
    iconByType: ICONS,
    indices: ALL_INDICES,
  })!;

  it("hands deck the marks object itself, never a fresh wrapper", () => {
    // deck compares data by reference. A new literal here re-uploads every
    // attribute on every render, which at a full window is megabytes a frame
    // for a camera move that changed no attribute at all.
    const layer = createGeoIconLayer({ marks, atlas: ATLAS });
    expect(layer.props.data).toBe(marks);
  });

  it("takes the pane's overlay depth stance rather than a default", () => {
    // Billboarded marks centred on the ground plane get their lower half
    // clipped without this -- the "domes" bug, reported from a real map.
    const layer = createGeoIconLayer({ marks, atlas: ATLAS });
    expect(layer.props.parameters).toEqual(GEO_OVERLAY_PARAMETERS);
  });

  it("billboards and sizes in pixels, like the discs it stands in for", () => {
    const layer = createGeoIconLayer({ marks, atlas: ATLAS });
    expect(layer.props.billboard).toBe(true);
    expect(layer.props.sizeUnits).toBe("pixels");
  });

  it("puts the active color-by value on the plate and keeps the glyph white", () => {
    const background = createGeoIconBackgroundLayer({
      marks,
      atlas: ATLAS,
      theme: "dark",
      zoom: 11,
    });
    const glyph = createGeoIconLayer({
      marks,
      atlas: ATLAS,
      theme: "dark",
      zoom: 11,
    });
    const getFillColor = background.props.getFillColor as (
      object: unknown,
      info: { index: number },
    ) => number[];
    expect(getFillColor(null, { index: 0 })).toEqual([10, 20, 30, 255]);
    expect(glyph.props.getColor).toEqual([255, 255, 255, 255]);
  });

  it("resolves a pick to the SCENE index, not to the subset's", () => {
    const onClick = vi.fn();
    const layer = createGeoIconLayer({ marks, atlas: ATLAS, onClick });
    (layer.props.onClick as (info: { index: number }) => void)({ index: 2 });
    expect(onClick).toHaveBeenCalledWith(2);
  });

  it("is not pickable without a handler, so it cannot swallow a click", () => {
    expect(createGeoIconLayer({ marks, atlas: ATLAS }).props.pickable).toBe(
      false,
    );
  });
});

describe("selection does not undo the icons", () => {
  it("keeps a glyphed node out of the focus layer", () => {
    // THE REGRESSION, reported as "when the node is clicked it turns into a
    // dot". Selecting a node adds a FOCUS layer built from the scene, which
    // carries the node's original radius -- so it drew a disc on top of the
    // glyph and the icon appeared to revert. The base disc layer's suppression
    // never applied here, because this layer is built from `scene` directly.
    const scene = fakeScene();
    const marks = buildGeoIconMarks({
      scene,
      iconByType: ICONS,
      indices: ALL_INDICES,
    });
    expect(marks).not.toBeNull();
    const suppressed = iconSuppressedIndices(marks!);
    // Nodes 0, 1 and 2 have icons; node 3 ("person") declares none.
    expect([...suppressed].sort()).toEqual([0, 1, 2]);

    // Focus everything, as selecting a well-connected node would.
    const focusNodes = Uint8Array.from([1, 1, 1, 1]);
    const withSuppression = buildGeoFocusNodeData(scene, focusNodes, suppressed);
    const without = buildGeoFocusNodeData(scene, focusNodes);

    // Only the un-iconed node survives; without the set, all four draw discs.
    expect(withSuppression.length).toBe(1);
    expect(without.length).toBe(4);
  });

  it("still focuses normally when the pane is drawing dots", () => {
    // An empty suppression set is the dots case, and it must not change what
    // the focus layer has always drawn.
    const scene = fakeScene();
    const focusNodes = Uint8Array.from([1, 0, 1, 0]);
    expect(buildGeoFocusNodeData(scene, focusNodes, new Set()).length).toBe(2);
    expect(buildGeoFocusNodeData(scene, focusNodes).length).toBe(2);
  });
});
