import { describe, expect, it } from "vitest";
import {
  closeRing,
  decodePolygon,
  decodeRing,
  openRing,
  ringIsClosed,
  ringSelfIntersection,
  validateRing,
} from "./ring";
import type { LngLat } from "./types";

const SQUARE: LngLat[] = [
  [-89.5, 43.0],
  [-89.0, 43.0],
  [-89.0, 43.5],
  [-89.5, 43.5],
  [-89.5, 43.0],
];

describe("decodeRing", () => {
  it("rejects a position that is out of range", () => {
    expect(decodeRing([[181, 0]])).toBeNull();
    expect(decodeRing([[0, 91]])).toBeNull();
  });

  it("rejects a non-numeric position", () => {
    expect(decodeRing([["-89.5", 43]])).toBeNull();
    expect(decodeRing([[Number.NaN, 43]])).toBeNull();
  });

  it("accepts a well-formed ring", () => {
    expect(decodeRing(SQUARE)).toEqual(SQUARE);
  });
});

describe("decodePolygon", () => {
  it("rejects an empty polygon", () => {
    expect(decodePolygon([])).toBeNull();
  });

  it("rejects the whole polygon when one ring is bad", () => {
    expect(decodePolygon([SQUARE, [[500, 0]]])).toBeNull();
  });
});

describe("closeRing / openRing", () => {
  it("closes an open vertex list without duplicating a closed one", () => {
    const open: LngLat[] = [
      [0, 0],
      [1, 0],
      [1, 1],
    ];
    const closed = closeRing(open);
    expect(closed).toHaveLength(4);
    expect(ringIsClosed(closed)).toBe(true);
    expect(closeRing(closed)).toHaveLength(4);
  });

  it("round-trips through openRing", () => {
    expect(openRing(SQUARE)).toHaveLength(SQUARE.length - 1);
  });
});

describe("validateRing", () => {
  it("accepts a simple square", () => {
    expect(validateRing(SQUARE).ok).toBe(true);
  });

  it("refuses fewer than three corners", () => {
    expect(validateRing([[0, 0], [1, 1], [0, 0]]).ok).toBe(false);
  });

  it("refuses an unclosed ring", () => {
    expect(validateRing(SQUARE.slice(0, 4)).ok).toBe(false);
  });

  it("refuses a repeated corner", () => {
    const doubled: LngLat[] = [
      [0, 0],
      [1, 0],
      [1, 0],
      [1, 1],
      [0, 0],
    ];
    expect(validateRing(doubled).message).toMatch(/repeats a corner/);
  });

  it("refuses a ring of collinear corners, which can only close by retracing", () => {
    const flat: LngLat[] = [
      [0, 0],
      [1, 0],
      [2, 0],
      [0, 0],
    ];
    expect(validateRing(flat).ok).toBe(false);
  });

  it("refuses a bowtie before the backend has to repair it", () => {
    // The classic two-gesture self-intersection: opposite corners swapped.
    const bowtie: LngLat[] = [
      [0, 0],
      [1, 1],
      [1, 0],
      [0, 1],
      [0, 0],
    ];
    const result = validateRing(bowtie);
    expect(result.ok).toBe(false);
    expect(result.message).toMatch(/crosses itself/);
    expect(result.crossing).toBeDefined();
  });

  it("refuses a ring whose corner lands exactly on a far edge", () => {
    const pinched: LngLat[] = [
      [0, 0],
      [4, 0],
      [4, 4],
      [2, 0],
      [0, 4],
      [0, 0],
    ];
    expect(validateRing(pinched).ok).toBe(false);
  });

  it("refuses a longitude outside the world", () => {
    const offWorld: LngLat[] = [
      [0, 0],
      [181, 0],
      [1, 1],
      [0, 0],
    ];
    expect(validateRing(offWorld).message).toMatch(/Longitude/);
  });
});

describe("ringSelfIntersection", () => {
  it("returns null for a convex ring", () => {
    expect(ringSelfIntersection(SQUARE)).toBeNull();
  });

  it("returns null for a concave but simple ring", () => {
    // An L shape: concave, still simple. The sweep must not confuse a
    // shared endpoint between neighbouring segments for a crossing.
    const ell: LngLat[] = [
      [0, 0],
      [3, 0],
      [3, 1],
      [1, 1],
      [1, 3],
      [0, 3],
      [0, 0],
    ];
    expect(ringSelfIntersection(ell)).toBeNull();
  });

  it("finds a crossing on a large ring without a quadratic walk", () => {
    // 1,000 points around a circle, then one vertex flung across it.
    const ring: LngLat[] = [];
    for (let i = 0; i < 1_000; i += 1) {
      const angle = (i / 1_000) * Math.PI * 2;
      ring.push([Math.cos(angle) * 10, Math.sin(angle) * 10]);
    }
    ring.push([ring[0][0], ring[0][1]]);
    expect(ringSelfIntersection(ring)).toBeNull();
    ring[500] = [ring[0][0], ring[0][1] + 0.0001];
    expect(ringSelfIntersection(ring)).not.toBeNull();
  });
});
