/**
 * Screen-space decluttering, under a camera that can tilt.
 *
 * The pane drew every label it was handed, so a metro's worth of long facility
 * names landed on the same few hundred pixels and composited into a solid
 * block. These pin the behaviour that fixes it.
 *
 * The pass used to work in Mercator WORLD pixels and read only ``zoom``,
 * because overlap in a flat Mercator view does not depend on where the camera
 * is centred. Pitch breaks that: near the horizon the same two facilities
 * compress into each other, so a world-pixel test would keep declaring a ridge
 * full of names legible while the screen showed one smear. The pass now
 * projects through a real viewport, and these pin both halves of that -- that
 * a tilted camera drops more names than a flat one, and that the flat case is
 * still translation-invariant when the camera moves WITH the data.
 */

import { describe, expect, it } from "vitest";

import {
  declutterGeoLabels,
  quantizeGeoLabelCamera,
  LABEL_BEARING_STEP_DEGREES,
  LABEL_PITCH_STEP_DEGREES,
  type GeoLabelCamera,
} from "./geoLabelDeclutter";
import {
  compareLabelRank,
  quantizeLabelZoom,
  type LabelTier,
} from "@lodge-labs/gpu-graph";
import { geoLabelBoxSize, type GeoLabelDatum } from "./geoNodeLayers";

let nextIndex = 0;

function label(
  id: string,
  position: [number, number, number],
  degree: number,
  text = "Norvale Packaging Company",
  tier: LabelTier = "ambient",
): GeoLabelDatum {
  return {
    id,
    nodeIndex: nextIndex++,
    label: text,
    position,
    offset: [0, 12],
    // Measured the same way ``buildGeoLabels`` measures it, so these cases
    // exercise the real box rather than a stand-in that could drift from it.
    box: geoLabelBoxSize(text),
    rank: { tier, degree, radius: 4 },
  };
}

/** The pass requires priority-descending input, which is what buildGeoLabels
 *  returns; these build lists by hand, so they sort the same way it does. */
function ranked(labels: GeoLabelDatum[]): GeoLabelDatum[] {
  return [...labels].sort((a, b) => compareLabelRank(a.rank, b.rank));
}

/** Zoom 10 is roughly a metro on screen: the case that smeared. */
const METRO_ZOOM = 10;

/** A pane-sized viewport centred on the facilities these cases build. */
function camera(overrides: Partial<GeoLabelCamera> = {}): GeoLabelCamera {
  return {
    longitude: -88.4,
    latitude: 44.2,
    zoom: METRO_ZOOM,
    pitch: 0,
    bearing: 0,
    width: 900,
    height: 700,
    ...overrides,
  };
}

const idsOf = (labels: GeoLabelDatum[]) => labels.map((l) => l.id).sort();

describe("declutterGeoLabels", () => {
  it("drops a name that lands on top of a more prominent one", () => {
    // Two facilities a few metres apart. Both were drawn, and the result was
    // two names occupying one run of pixels and neither being readable.
    const kept = declutterGeoLabels(
      ranked([
        label("big", [-88.45, 44.2, 0], 30),
        label("small", [-88.4501, 44.2001, 0], 2),
      ]),
      camera(),
    );

    expect(idsOf(kept)).toEqual(["big"]);
  });

  it("keeps both when they are far enough apart to read", () => {
    const kept = declutterGeoLabels(
      ranked([
        label("west", [-88.5, 44.2, 0], 30),
        label("east", [-88.3, 44.2, 0], 2),
      ]),
      camera(),
    );

    expect(idsOf(kept)).toEqual(["east", "west"]);
  });

  it("reveals more names as the operator zooms in", () => {
    // The payoff for filtering on overlap rather than on a count: the same
    // candidate set is comfortable zoomed in and impossible zoomed out, so
    // zooming has to be able to uncover names a fixed cap would have burned.
    const labels = ranked(
      Array.from({ length: 40 }, (_, i) =>
        label(
          `site-${i}`,
          [-88.4 + i * 0.004, 44.2 + (i % 5) * 0.004, 0],
          40 - i,
        ),
      ),
    );

    const far = declutterGeoLabels(labels, camera({ zoom: 8 }));
    const near = declutterGeoLabels(labels, camera({ zoom: 14 }));

    expect(near.length).toBeGreaterThan(far.length);
    expect(far.length).toBeLessThan(labels.length);
  });

  it("keeps a pinned label over a larger neighbour sitting on it", () => {
    // The one name an operator explicitly asked for cannot be the one that
    // gets dropped, however prominent whatever it overlaps happens to be.
    const kept = declutterGeoLabels(
      ranked([
        label("huge", [-88.45, 44.2, 0], 9_999),
        label("selected", [-88.4501, 44.2001, 0], 1, undefined, "pinned"),
      ]),
      camera(),
    );

    expect(idsOf(kept)).toEqual(["selected"]);
  });

  it("keeps every pinned label even when they land on each other", () => {
    // Rank alone cannot express this: sorting only decides WHICH pinned label
    // wins, and the loser is still discarded. Selecting a node and hovering
    // its immediate neighbour puts two pinned names on nearly the same pixel,
    // and dropping either one is dropping something explicitly asked for.
    const kept = declutterGeoLabels(
      ranked([
        label("selected", [-88.45, 44.2, 0], 5, undefined, "pinned"),
        label("hovered", [-88.4501, 44.2001, 0], 1, undefined, "pinned"),
      ]),
      camera(),
    );

    expect(idsOf(kept)).toEqual(["hovered", "selected"]);
  });

  it("still makes ambient labels yield to a pinned one", () => {
    // Unconditional placement must not mean invisible: a pinned label claims
    // its box, so an ambient name cannot be drawn through it.
    const kept = declutterGeoLabels(
      ranked([
        label("selected", [-88.45, 44.2, 0], 1, undefined, "pinned"),
        label("ambient", [-88.4501, 44.2001, 0], 40),
      ]),
      camera(),
    );

    expect(idsOf(kept)).toEqual(["selected"]);
  });

  it("gives the same answer when the camera moves with the data", () => {
    // The weaker invariant that survives the move to screen space, and the one
    // that actually matters: translating the whole scene and the camera
    // together is the same picture, so it must be the same answer. (The OLD
    // invariant -- that panning alone changes nothing -- is false under pitch,
    // which is why the camera is now a memo key rather than just the zoom.)
    const at = (lonShift: number) =>
      ranked(
        Array.from({ length: 30 }, (_, i) =>
          label(
            `site-${i}`,
            [-88.4 + lonShift + i * 0.01, 44.2 + (i % 4) * 0.01, 0],
            30 - i,
          ),
        ),
      );

    expect(
      idsOf(declutterGeoLabels(at(0), camera({ longitude: -88.4 }))),
    ).toEqual(idsOf(declutterGeoLabels(at(5), camera({ longitude: -83.4 }))));
  });

  it("drops more names under a tilted camera than a flat one", () => {
    // The reason this file was rewritten. Under pitch the far half of the
    // frame compresses towards the horizon, so names that cleared each other
    // overhead now collide. A world-pixel test could not see this and went on
    // reporting the ridge as legible.
    const labels = ranked(
      Array.from({ length: 60 }, (_, i) =>
        label(
          `site-${i}`,
          [-88.4 + (i % 10) * 0.01, 44.2 + Math.floor(i / 10) * 0.02, 0],
          60 - i,
        ),
      ),
    );

    const flat = declutterGeoLabels(labels, camera({ pitch: 0 }));
    const tilted = declutterGeoLabels(labels, camera({ pitch: 55 }));

    expect(tilted.length).toBeLessThan(flat.length);
  });

  it("does not let the ground behind the camera steal boxes", () => {
    // A perspective projection mirrors a point behind the camera back into
    // frame, so without the cull such a label arrives with a plausible
    // on-screen anchor and evicts a facility that is genuinely visible. That
    // is a wrong answer, not a slow one.
    const visible = label("in-front", [-88.4, 44.25, 0], 1);
    const behind = label("behind", [-88.4, 40.0, 0], 9_999);

    const kept = declutterGeoLabels(
      ranked([visible, behind]),
      camera({ pitch: 60, bearing: 0 }),
    );

    expect(idsOf(kept)).not.toContain("behind");
    expect(idsOf(kept)).toContain("in-front");
  });

  it("culls past the horizon by depth, not by where the pixels landed", () => {
    // The margin cull happens to catch most of these, which is exactly why
    // this is pinned separately: the depth test is what makes it correct
    // rather than lucky. Ground beyond the horizon projects with a clip depth
    // above 1 while ground in front stays below it, so this holds even for a
    // mirrored point whose x/y land inside the frame.
    const vp = {
      pitch: 60,
      bearing: 0,
      longitude: -88.4,
      latitude: 44.2,
    };
    const beyondHorizon = label("beyond", [-88.4, 43.0, 0], 9_999);
    const inFront = label("front", [-88.4, 44.21, 0], 1);

    const kept = declutterGeoLabels(
      ranked([beyondHorizon, inFront]),
      camera(vp),
    );

    expect(idsOf(kept)).toEqual(["front"]);
  });

  it("ignores candidates well outside the frame", () => {
    // Culling was previously refused because it reintroduced a pan dependency
    // for no gain. The pan dependency is now unavoidable, so an off-screen
    // name is pure cost -- and under pitch it is worse than cost, because the
    // ones that pile up against the horizon steal boxes from what is in view.
    const onScreen = label("here", [-88.4, 44.2, 0], 1);
    const faraway = label("far", [10.0, 44.2, 0], 9_999);

    const kept = declutterGeoLabels(ranked([onScreen, faraway]), camera());

    expect(idsOf(kept)).toEqual(["here"]);
  });

  it("does not drop a survivor when a less important label is added", () => {
    // Greedy is chosen over a best-fit packing for exactly this: a label that
    // survived must not disappear because something lower-priority arrived
    // elsewhere on the map. That would read as flicker during a pan.
    const base = ranked([
      label("a", [-88.5, 44.2, 0], 30),
      label("b", [-88.3, 44.2, 0], 20),
    ]);
    const withExtra = ranked([...base, label("c", [-88.4, 44.4, 0], 1)]);

    const before = idsOf(declutterGeoLabels(base, camera()));
    const after = idsOf(declutterGeoLabels(withExtra, camera()));

    for (const id of before) expect(after).toContain(id);
  });

  it("measures a long name as wider than a short one", () => {
    // Width is a character count, so a long facility name has to claim more
    // room. Two names that clear each other when short must collide when one
    // of them runs long, or the smear comes back for exactly the labels that
    // caused it.
    const near: [number, number, number] = [-88.42, 44.2, 0];
    const short = ranked([
      label("a", [-88.45, 44.2, 0], 30, "Ace"),
      label("b", near, 2, "Bee"),
    ]);
    const long = ranked([
      label("a", [-88.45, 44.2, 0], 30, "Norvale Packaging Company Eastford"),
      label("b", near, 2, "Norvale Packaging Company Nellor"),
    ]);

    expect(declutterGeoLabels(short, camera())).toHaveLength(2);
    expect(declutterGeoLabels(long, camera())).toHaveLength(1);
  });

  it("draws nothing before the pane has been measured", () => {
    // A zero-sized viewport is a pane that has not laid out yet. Projecting
    // into it yields degenerate coordinates, and every box comparing false
    // would let the whole candidate pool draw at once -- the exact smear this
    // pass exists to prevent.
    const labels = ranked([
      label("a", [-88.45, 44.2, 0], 30),
      label("b", [-88.4501, 44.2001, 0], 2),
    ]);

    expect(declutterGeoLabels(labels, camera({ width: 0 }))).toEqual([]);
    expect(declutterGeoLabels(labels, camera({ height: 0 }))).toEqual([]);
  });

  it("returns nothing for no candidates rather than building a viewport", () => {
    expect(declutterGeoLabels([], camera())).toEqual([]);
  });
});

describe("quantizeGeoLabelCamera", () => {
  it("rounds pitch and bearing onto their steps", () => {
    const quantized = quantizeGeoLabelCamera(
      camera({ pitch: 47, bearing: 37 }),
    );

    expect(quantized.pitch % LABEL_PITCH_STEP_DEGREES).toBe(0);
    expect(quantized.bearing % LABEL_BEARING_STEP_DEGREES).toBe(0);
    expect(quantized.pitch).toBe(45);
    expect(quantized.bearing).toBe(30);
  });

  it("holds one answer across a small pan and moves on a large one", () => {
    // The whole point of quantizing the centre: a drag must cross a handful of
    // cells rather than emit a new key on every frame, or deck re-uploads the
    // label glyphs continuously.
    const base = quantizeGeoLabelCamera(camera());
    const nudged = quantizeGeoLabelCamera(
      camera({ longitude: -88.4 + 0.0001 }),
    );
    const moved = quantizeGeoLabelCamera(
      camera({ longitude: -88.4 + 2 }),
    );

    expect(nudged.longitude).toBe(base.longitude);
    expect(moved.longitude).not.toBe(base.longitude);
  });

  it("crosses the same number of cells whatever the pane size", () => {
    // The centre grid scales with the viewport, so a four-up cell and a
    // full-screen map behave the same for the same gesture rather than the
    // small pane recomputing eight times as often.
    const panBy = (width: number, degrees: number) => {
      const a = quantizeGeoLabelCamera(camera({ width }));
      const b = quantizeGeoLabelCamera(
        camera({ width, longitude: -88.4 + degrees }),
      );
      return a.longitude === b.longitude;
    };

    // A pan of one eighth of the viewport, expressed in degrees, must behave
    // the same way for both sizes.
    expect(panBy(400, 0.0001)).toBe(panBy(1600, 0.0001));
  });

  it("returns equal FIELDS across a nudge, which is what callers must key on", () => {
    // The trap this guards, stated so it cannot come back: quantizing makes
    // the answer change in steps, but the quantizer still returns a NEW OBJECT
    // every call. A memo keyed on that object gets a fresh identity on every
    // frame of a drag regardless, so the declutter reruns, hands back a new
    // array, and deck re-uploads every glyph -- the exact cost the
    // quantization exists to avoid, reintroduced one indirection later.
    // Callers key on the destructured numbers; these are those numbers.
    const base = quantizeGeoLabelCamera(camera());
    const nudged = quantizeGeoLabelCamera(
      camera({ longitude: -88.4 + 0.0001, pitch: 1, bearing: 2 }),
    );

    expect(nudged).not.toBe(base);
    expect(nudged.longitude).toBe(base.longitude);
    expect(nudged.latitude).toBe(base.latitude);
    expect(nudged.zoom).toBe(base.zoom);
    expect(nudged.pitch).toBe(base.pitch);
    expect(nudged.bearing).toBe(base.bearing);
  });

  it("snaps the zoom itself rather than trusting a caller to pre-snap it", () => {
    // The quantizer owns every dimension, zoom included. It used to take a
    // pre-quantized zoom as a second argument, which left the call site
    // holding the invariant that the zoom the camera is snapped to is the same
    // zoom the viewport is built at.
    const quantized = quantizeGeoLabelCamera(camera({ zoom: 10.37 }));
    expect(quantized.zoom).toBe(quantizeLabelZoom(10.37));
  });

  it("survives a camera that is not a number yet", () => {
    const quantized = quantizeGeoLabelCamera(
      camera({ longitude: Number.NaN, pitch: Number.NaN }),
    );

    expect(Number.isFinite(quantized.longitude)).toBe(true);
    expect(Number.isFinite(quantized.pitch)).toBe(true);
  });
});
