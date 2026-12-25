/**
 * The icon texture, and the ways it can be wrong without looking wrong.
 *
 * Two failures are invisible on screen and both are covered here. A blank atlas
 * draws marks that are simply absent, which is indistinguishable from a
 * facility that is not in the data -- so every path either draws or throws. A
 * mis-packed mapping draws the WRONG GLYPH, which is worse than a blank one,
 * because it is confidently legible and says a refinery is a hospital.
 */

import { describe, expect, it } from "vitest";

import {
  drawGeoIconAtlas,
  geoIconAtlasKey,
  packGeoIconAtlas,
  resolveTablerIconNodeSet,
  tablerIconExportName,
  tablerIconNodeSet,
  GeoIconAtlasError,
  GEO_ICON_CELL_PX,
  type GeoIconNodeSet,
} from "./geoIconAtlas";

/** A recording 2D context. The rasterizer is exercised without a DOM, which is
 *  the only place a blank atlas is catchable -- in a browser it is invisible. */
function stubContext() {
  const calls: string[] = [];
  return {
    calls,
    context: {
      strokeStyle: "",
      fillStyle: "",
      lineJoin: "",
      lineCap: "",
      lineWidth: 0,
      save: () => calls.push("save"),
      restore: () => calls.push("restore"),
      translate: (x: number, y: number) => calls.push(`translate ${x} ${y}`),
      scale: (x: number) => calls.push(`scale ${x.toFixed(3)}`),
      stroke: (path: unknown) => calls.push(`stroke ${String(path)}`),
      fill: (path: unknown) => calls.push(`fill ${String(path)}`),
    } as unknown as CanvasRenderingContext2D,
  };
}

function stubCanvas(recorder: ReturnType<typeof stubContext>) {
  return (width: number, height: number) =>
    ({
      width,
      height,
      getContext: () => recorder.context,
    }) as unknown as HTMLCanvasElement;
}

/** Path2D does not exist under the node test environment; the seam that lets
 *  this be tested at all also lets the definition be asserted. */
const createPath = (definition: string) => definition as unknown as Path2D;

const NODES: GeoIconNodeSet = {
  "building-factory": [["path", { d: "M4 21h16" }]] as never,
  "map-pin": [["path", { d: "M9 11a3 3 0" }]] as never,
  "circle-dot": [
    ["path", { d: "M12 12m-9 0" }],
    ["path", { d: "M12 12m-1 0", fill: "currentColor" }],
    ["path", { d: "M1 1", stroke: "none" }],
  ] as never,
};

describe("packGeoIconAtlas", () => {
  it("gives every icon its own cell", () => {
    const { mapping } = packGeoIconAtlas(["a", "b", "c", "d"]);
    const cells = Object.values(mapping).map((cell) => `${cell.x},${cell.y}`);
    expect(new Set(cells).size).toBe(4);
  });

  it("packs distinct names only, so a window of 200k nodes packs its types", () => {
    const { mapping } = packGeoIconAtlas(["a", "a", "a", "b"]);
    expect(Object.keys(mapping)).toEqual(["a", "b"]);
  });

  it("is stable under input order, so the same set is the same texture", () => {
    // The mapping decides which glyph a name draws. If order changed the
    // packing, a window that merely reordered its types would silently draw
    // every icon as a different icon.
    expect(packGeoIconAtlas(["b", "a"])).toEqual(packGeoIconAtlas(["a", "b"]));
  });

  it("marks every cell as a mask, which is what keeps the colour channel", () => {
    // Without ``mask`` deck ignores getColor and draws the raw texture, so the
    // object-state colour the pane already computes would vanish.
    const { mapping } = packGeoIconAtlas(["a"]);
    expect(mapping.a.mask).toBe(true);
  });

  it("anchors the glyph at its centre, not at its foot", () => {
    // A bottom anchor reads as a pin dropped NEAR a place; these marks are AT
    // one, and the discs they replace are centred too.
    const { mapping } = packGeoIconAtlas(["a"]);
    expect(mapping.a.anchorX).toBe(GEO_ICON_CELL_PX / 2);
    expect(mapping.a.anchorY).toBe(GEO_ICON_CELL_PX / 2);
  });

  it("keeps the texture square-ish rather than one long row", () => {
    const { width, height } = packGeoIconAtlas(["a", "b", "c", "d", "e"]);
    expect(width).toBe(3 * GEO_ICON_CELL_PX);
    expect(height).toBe(2 * GEO_ICON_CELL_PX);
  });

  it("answers an empty layout for no icons rather than a 0x0 texture claim", () => {
    expect(packGeoIconAtlas([])).toEqual({ mapping: {}, width: 0, height: 0 });
  });
});

describe("geoIconAtlasKey", () => {
  it("is the same for the same set however it arrived", () => {
    // deck compares iconAtlas by reference, so this string is what a memo keys
    // on. If it changed with array identity the texture would be rebuilt and
    // re-uploaded on every render.
    expect(geoIconAtlasKey(["b", "a", "a"])).toBe(geoIconAtlasKey(["a", "b"]));
  });

  it("changes when the set does", () => {
    expect(geoIconAtlasKey(["a"])).not.toBe(geoIconAtlasKey(["a", "b"]));
  });
});

describe("drawGeoIconAtlas", () => {
  const draw = (names: string[], nodes = NODES) => {
    const recorder = stubContext();
    const atlas = drawGeoIconAtlas({
      names,
      nodes,
      createCanvas: stubCanvas(recorder),
      createPath,
    });
    return { atlas, calls: recorder.calls, context: recorder.context };
  };

  it("strokes an outline glyph", () => {
    const { calls } = draw(["building-factory"]);
    expect(calls).toContain("stroke M4 21h16");
  });

  it("fills the nodes the set marks as filled, and strokes the rest", () => {
    // 80 nodes across the whole Tabler set are solid -- the dot of an "i", the
    // pupil of an eye. Stroking them leaves a hole; filling the outline nodes
    // turns every glyph into a blob. Both render successfully.
    const { calls } = draw(["circle-dot"]);
    expect(calls).toContain("stroke M12 12m-9 0");
    expect(calls).toContain("fill M12 12m-1 0");
  });

  it("skips a node the set marks stroke=none rather than drawing it", () => {
    const { calls } = draw(["circle-dot"]);
    expect(calls).not.toContain("stroke M1 1");
  });

  it("draws white, so getColor decides what colour a mark is", () => {
    const { context } = draw(["map-pin"]);
    expect(context.strokeStyle).toBe("#ffffff");
    expect(context.fillStyle).toBe("#ffffff");
  });

  it("places each glyph inside its own cell", () => {
    const { calls } = draw(["building-factory", "map-pin"]);
    // Sorted packing puts building-factory first at x=0 and map-pin second.
    expect(calls).toContain("translate 4 4");
    expect(calls).toContain(`translate ${GEO_ICON_CELL_PX + 4} 4`);
  });

  it("sizes the canvas to the packing", () => {
    const { atlas } = draw(["a1", "a2", "a3", "a4"], {
      a1: [["path", { d: "M0 0" }]] as never,
      a2: [["path", { d: "M0 0" }]] as never,
      a3: [["path", { d: "M0 0" }]] as never,
      a4: [["path", { d: "M0 0" }]] as never,
    });
    expect(atlas.image.width).toBe(2 * GEO_ICON_CELL_PX);
    expect(atlas.image.height).toBe(2 * GEO_ICON_CELL_PX);
  });

  it("NAMES an icon that does not exist rather than drawing nothing", () => {
    // The ordinary way this goes wrong: an operator typed the icon name into a
    // type definition. "The icons did not appear" is unactionable; "there is no
    // Tabler outline icon named factury" is a five-second fix.
    expect(() => draw(["factury"])).toThrow(GeoIconAtlasError);
    expect(() => draw(["factury"])).toThrow(/factury/);
  });

  it("throws rather than returning a blank atlas with no context", () => {
    const recorder = stubContext();
    expect(() =>
      drawGeoIconAtlas({
        names: ["map-pin"],
        nodes: NODES,
        createCanvas: () =>
          ({ getContext: () => null }) as unknown as HTMLCanvasElement,
        createPath,
      }),
    ).toThrow(GeoIconAtlasError);
    expect(recorder.calls).toHaveLength(0);
  });

  it("refuses to build an atlas of nothing", () => {
    // Reached only by a caller that decided to draw icons and then had none,
    // which is a caller with a bug. An empty texture would draw every mark as
    // an untextured square.
    expect(() => draw([])).toThrow(GeoIconAtlasError);
  });

  it("refuses a node kind it cannot draw rather than skipping it", () => {
    // The whole outline set is paths today. A future set that adds a circle
    // would otherwise draw a partial glyph and report nothing.
    expect(() =>
      draw(["odd"], { odd: [["circle", { cx: "1" }]] as never }),
    ).toThrow(/circle/);
  });

  it("carries the key it was built for, so a caller can prove it matches", () => {
    const { atlas } = draw(["map-pin", "building-factory"]);
    expect(atlas.key).toBe(geoIconAtlasKey(["building-factory", "map-pin"]));
  });

  it("does not silently succeed when Path2D is missing", () => {
    // The default path factory is the browser global. Under node it must throw
    // rather than produce a canvas nothing was ever drawn into.
    const recorder = stubContext();
    expect(() =>
      drawGeoIconAtlas({
        names: ["map-pin"],
        nodes: NODES,
        createCanvas: stubCanvas(recorder),
      }),
    ).toThrow(GeoIconAtlasError);
  });
});

describe("tablerIconExportName", () => {
  it("converts the kebab name an operator types to the module Tabler ships", () => {
    expect(tablerIconExportName("building-factory")).toBe("IconBuildingFactory");
    expect(tablerIconExportName("map-pin")).toBe("IconMapPin");
    expect(tablerIconExportName("truck")).toBe("IconTruck");
  });

  it("handles the digit names the set has, without a special case", () => {
    expect(tablerIconExportName("a-b-2")).toBe("IconAB2");
  });

  it("refuses an empty name rather than importing Icon", () => {
    expect(() => tablerIconExportName("")).toThrow(GeoIconAtlasError);
    expect(() => tablerIconExportName("---")).toThrow(GeoIconAtlasError);
  });
});

describe("the icon package the app already bundles", () => {
  it("resolves the icons an ontology is likely to name", async () => {
    // Guards the assumption the module rests on: that a Tabler component is a
    // forwardRef whose render yields the paths. A package reshuffle would
    // otherwise surface as a blank glyph in a browser, where a missing mark is
    // invisible.
    const registry = (await import("@tabler/icons-react")) as unknown as Record<
      string,
      unknown
    >;
    const nodes = tablerIconNodeSet(
      [
        "building-factory",
        "building-store",
        "building-warehouse",
        "map-pin",
        "packages",
        "player-play",
        "square-check",
        "truck",
      ],
      registry,
    );
    for (const name of Object.keys(nodes)) {
      expect(nodes[name].length, `${name} is empty`).toBeGreaterThan(0);
    }
  });

  it("yields only path nodes, which is what the renderer assumes", async () => {
    const registry = (await import("@tabler/icons-react")) as unknown as Record<
      string,
      unknown
    >;
    const nodes = tablerIconNodeSet(["building-factory", "map-pin"], registry);
    const tags = new Set<string>();
    for (const name of Object.keys(nodes)) {
      for (const node of nodes[name]) tags.add((node as unknown as [string])[0]);
    }
    expect([...tags]).toEqual(["path"]);
  });

  it("names an icon that does not exist rather than yielding nothing", () => {
    expect(() => tablerIconNodeSet(["factury"], {})).toThrow(/factury/);
  });

  it("keeps valid icons when another declaration is invalid", async () => {
    const registry = (await import("@tabler/icons-react")) as unknown as Record<
      string,
      unknown
    >;
    const result = resolveTablerIconNodeSet(
      ["building-store", "factury"],
      registry,
    );
    expect(Object.keys(result.nodes)).toEqual(["building-store"]);
    expect(result.faults).toHaveLength(1);
    expect(result.faults[0]).toMatch(/factury/);
  });

  it("refuses a registry whose components stopped matching the shape", () => {
    // The failure a package upgrade would produce. Silently yielding zero
    // nodes would rasterize a blank atlas, which draws no marks at all.
    expect(() =>
      tablerIconNodeSet(["map-pin"], { IconMapPin: { render: () => ({}) } }),
    ).toThrow(/component shape/);
  });

  it("rasterizes a REAL icon end to end", async () => {
    // The two halves are tested separately against stub data, which leaves the
    // seam between them untested -- and that seam is where a package change
    // lands. This is the one test that fails if Tabler's real geometry stops
    // feeding the real rasterizer.
    const registry = (await import("@tabler/icons-react")) as unknown as Record<
      string,
      unknown
    >;
    const nodes = tablerIconNodeSet(["building-factory"], registry);
    const recorder = stubContext();
    const atlas = drawGeoIconAtlas({
      names: ["building-factory"],
      nodes,
      createCanvas: stubCanvas(recorder),
      createPath,
    });
    expect(atlas.mapping["building-factory"]).toBeDefined();
    expect(recorder.calls.filter((call) => call.startsWith("stroke")).length).toBe(4);
  });
});
