/**
 * The shared label declutter.
 *
 * Both views drew every label they selected, so a dense cluster's names landed
 * on the same pixels and composited into a solid block. These pin the greedy
 * placement that fixes it, the tier ordering that decides who survives, and
 * the glyph metrics the boxes are measured with.
 */

import { describe, expect, it } from "vitest";

import {
  compareLabelRank,
  declutterLabels,
  LABEL_MAX_GLYPHS,
  labelDisplayText,
  labelWidthEm,
  type LabelRank,
} from "../src/labels.ts";

/** A label 60px wide and 10px tall, centred on x. */
interface Probe {
  id: string;
  x: number;
  y: number;
  rank: LabelRank;
  width?: number;
}

const spec = {
  anchor: (p: Probe) => ({
    x: p.x,
    y: p.y,
    offsetY: 0,
    width: p.width ?? 60,
    height: 10,
  }),
  pinned: (p: Probe) => p.rank.tier === "pinned",
};

function probe(
  id: string,
  x: number,
  degree = 1,
  tier: LabelRank["tier"] = "ambient",
): Probe {
  return { id, x, y: 0, rank: { tier, degree, radius: 1 } };
}

const idsOf = (items: Probe[]) => items.map((p) => p.id);

describe("declutterLabels", () => {
  it("drops a label whose box lands on one already placed", () => {
    const kept = declutterLabels([probe("a", 0), probe("b", 20)], spec);

    expect(idsOf(kept)).toEqual(["a"]);
  });

  it("keeps labels far enough apart to read as two names", () => {
    const kept = declutterLabels([probe("a", 0), probe("b", 200)], spec);

    expect(idsOf(kept)).toEqual(["a", "b"]);
  });

  it("separates survivors rather than merely not overlapping them", () => {
    // Boxes a pixel apart still read as one run of text, so the gap is part
    // of the contract: two labels exactly touching must not both survive.
    const kept = declutterLabels([probe("a", 0), probe("b", 61)], spec);

    expect(idsOf(kept)).toEqual(["a"]);
  });

  it("draws a pinned label over whatever it overlaps", () => {
    const kept = declutterLabels(
      [probe("selected", 0, 1, "pinned"), probe("ambient", 20)],
      spec,
    );

    expect(idsOf(kept)).toEqual(["selected"]);
  });

  it("keeps every pinned label even when they land on each other", () => {
    // Selecting a node and hovering its neighbour puts two explicitly-asked-for
    // names on the same pixel. Dropping either is dropping something asked for.
    const kept = declutterLabels(
      [probe("selected", 0, 1, "pinned"), probe("hovered", 10, 1, "pinned")],
      spec,
    );

    expect(idsOf(kept)).toEqual(["selected", "hovered"]);
  });

  it("does not drop a survivor when a lesser label is added", () => {
    // Greedy over best-fit is chosen for this: a label that survived must not
    // vanish because something lower-priority appeared elsewhere.
    const base = [probe("a", 0), probe("b", 200)];
    const before = idsOf(declutterLabels(base, spec));
    const after = idsOf(declutterLabels([...base, probe("c", 400)], spec));

    for (const id of before) expect(after).toContain(id);
  });

  it("shows only pinned labels when the projection produced nothing finite", () => {
    // A non-finite zoom takes every box to NaN, and NaN fails every comparison
    // in the overlap test, so nothing would filter anything and the whole
    // candidate pool would draw at once, the exact smear this prevents.
    const kept = declutterLabels(
      [
        { ...probe("pinned", 0, 1, "pinned"), x: Number.NaN },
        { ...probe("ambient", 0), x: Number.NaN },
      ],
      spec,
    );

    expect(idsOf(kept)).toEqual(["pinned"]);
  });

  it("returns nothing for no candidates", () => {
    expect(declutterLabels([], spec)).toEqual([]);
  });
});

describe("compareLabelRank", () => {
  const rank = (
    tier: LabelRank["tier"],
    degree: number,
    radius = 0,
  ): LabelRank => ({ tier, degree, radius });

  it("orders pinned above the neighbourhood above ambient", () => {
    expect(compareLabelRank(rank("pinned", 0), rank("priority", 999))).
      toBeLessThan(0);
    expect(compareLabelRank(rank("priority", 0), rank("ambient", 999))).
      toBeLessThan(0);
  });

  it("ranks the better-connected node first within a tier", () => {
    // The point of the whole ranking: a hub keeps its name even when the
    // graph is sized by something that draws it small.
    expect(
      compareLabelRank(rank("ambient", 240, 2), rank("ambient", 2, 400)),
    ).toBeLessThan(0);
  });

  it("falls back to drawn size between equally connected nodes", () => {
    expect(
      compareLabelRank(rank("ambient", 5, 40), rank("ambient", 5, 4)),
    ).toBeLessThan(0);
  });

  it("cannot let a hub outrank the selection, however large its degree", () => {
    // An arithmetic encoding (tier floors plus a weighted degree) has to
    // keep each tier's range disjoint, and degree is bounded only by the node
    // count. A big enough hub silently overflowed its tier and outranked the
    // label a user had explicitly clicked.
    expect(
      compareLabelRank(rank("pinned", 0, 0), rank("ambient", 10_000_000, 0)),
    ).toBeLessThan(0);
  });
});

describe("glyph metrics", () => {
  it("measures Latin text at the monospace advance", () => {
    expect(labelWidthEm("ABCD")).toBeCloseTo(4 * 0.6);
  });

  it("measures full-width scripts at a full em", () => {
    // Monaco has no CJK coverage, so those glyphs fall back to a full-width
    // face. Measured at the Latin advance they under-reserve their box by a
    // third, which puts the smear back for exactly those datasets.
    expect(labelWidthEm("東京配送センター")).toBeCloseTo(8);
    expect(labelWidthEm("서울")).toBeCloseTo(2);
  });

  it("counts an astral character once, not twice", () => {
    // An emoji is two UTF-16 code units, so a length-based measure would
    // reserve double the room it needs.
    expect(labelWidthEm("🚚")).toBeCloseTo(1);
  });

  it("leaves a name short enough to draw alone", () => {
    expect(labelDisplayText("Norvale Packaging")).toBe("Norvale Packaging");
  });

  it("ellipsizes a name too long to draw", () => {
    // Display only: the node keeps its full name. Canonical names run to
    // 512 characters, which is thousands of pixels of text and a font atlas
    // that only ever grows.
    const drawn = labelDisplayText("M".repeat(400));

    expect(Array.from(drawn)).toHaveLength(LABEL_MAX_GLYPHS);
    expect(drawn.endsWith("…")).toBe(true);
  });

  it("counts the cap in glyphs, so astral names are not cut short", () => {
    const drawn = labelDisplayText("🚚".repeat(200));

    expect(Array.from(drawn)).toHaveLength(LABEL_MAX_GLYPHS);
  });
});
