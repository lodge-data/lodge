/**
 * Compaction has to remove emptiness without redrawing the graph.
 *
 * A subset inherits the whole graph's layout, so filtering leaves survivors as
 * far apart as they ever were with nothing between them. These pin both sides
 * of the trade: the voids collapse, and everything that carries meaning --
 * relative order, local spacing, direction between near neighbours -- comes
 * through untouched.
 */

import { describe, expect, it } from "vitest";

import {
  buildAxisCompaction,
  compactCoordinate,
} from "./subsetCompaction";

const map = (values: number[], maxGap: number, at: number) => {
  const axis = buildAxisCompaction(values, maxGap);
  if (!axis) throw new Error("expected a compaction");
  return compactCoordinate(axis, at);
};

describe("buildAxisCompaction", () => {
  it("collapses a void to the cap", () => {
    // Two nodes a thousand units apart, with nothing in between: exactly the
    // case where a filter removed everything that used to fill the space.
    expect(map([0, 1000], 40, 1000)).toBeCloseTo(40);
  });

  it("leaves spacing under the cap exactly as it was", () => {
    // Local structure is the part worth keeping. Nothing here is a void, so
    // nothing should move at all.
    for (const at of [0, 10, 25, 30]) {
      expect(map([0, 10, 25, 30], 40, at)).toBeCloseTo(at);
    }
  });

  it("keeps relative order", () => {
    const axis = buildAxisCompaction([0, 500, 510, 4000], 40)!;
    const mapped = [0, 500, 510, 4000].map((v) => compactCoordinate(axis, v));

    for (let i = 1; i < mapped.length; i += 1) {
      expect(mapped[i]!).toBeGreaterThan(mapped[i - 1]!);
    }
  });

  it("keeps a close pair close while pulling a far one in", () => {
    // The shape claim, stated concretely: 500 and 510 are neighbours and stay
    // ten apart; the 3,490-unit void before 4000 becomes the cap.
    const axis = buildAxisCompaction([0, 500, 510, 4000], 40)!;
    const at = (v: number) => compactCoordinate(axis, v);

    expect(at(510) - at(500)).toBeCloseTo(10);
    expect(at(4000) - at(510)).toBeCloseTo(40);
  });

  it("interpolates a coordinate sitting inside a collapsed gap", () => {
    // A node halfway across a void should land halfway across the compacted
    // one, not snap to either end.
    expect(map([0, 1000], 40, 500)).toBeCloseTo(20);
  });

  it("carries coordinates outside the knots rather than piling them up", () => {
    // Hidden nodes are mapped too, so the drawn set stays coherent with them.
    // They must not collapse onto the subset's edge.
    const axis = buildAxisCompaction([0, 1000], 40)!;

    expect(compactCoordinate(axis, -7)).toBeCloseTo(-7);
    expect(compactCoordinate(axis, 1007)).toBeCloseTo(47);
  });

  it("treats coincident coordinates as one knot", () => {
    const axis = buildAxisCompaction([5, 5, 5, 900], 40)!;

    expect(compactCoordinate(axis, 5)).toBeCloseTo(5);
    expect(compactCoordinate(axis, 900)).toBeCloseTo(45);
  });

  it("declines when there is nothing to compact", () => {
    expect(buildAxisCompaction([], 40)).toBeNull();
    expect(buildAxisCompaction([5], 40)).toBeNull();
    expect(buildAxisCompaction([5, 5, 5], 40)).toBeNull();
    expect(buildAxisCompaction([0, 1000], 0)).toBeNull();
  });

  it("is deterministic, so a subset draws the same way every time", () => {
    // The property that keeps a precomputed layout feeling precomputed: no
    // iteration, no randomness, same picture on every render.
    const values = [0, 12, 900, 905, 4000];
    const once = buildAxisCompaction(values, 40)!;
    const twice = buildAxisCompaction([...values].reverse(), 40)!;

    expect(Array.from(once.to)).toEqual(Array.from(twice.to));
  });

  it("shrinks a sparse subset far more than a dense one", () => {
    const sparse = buildAxisCompaction([0, 5000, 10000], 40)!;
    const dense = buildAxisCompaction([0, 20, 40], 40)!;

    const extent = (a: typeof sparse) => a.to[a.to.length - 1]! - a.to[0]!;
    expect(extent(sparse)).toBeCloseTo(80);
    expect(extent(dense)).toBeCloseTo(40);
  });
});
