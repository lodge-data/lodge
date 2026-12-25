import { describe, expect, it } from "vitest";

import { padded, placeCard } from "./tourGeometry";

const view = { width: 1200, height: 800 };
const card = { width: 320, height: 180 };

describe("placeCard", () => {
  it("centres the card when there is no hole", () => {
    expect(placeCard(null, card, view)).toEqual({ top: 310, left: 440 });
  });

  it("puts the card to the right of a hole in the left rail", () => {
    const hole = { top: 100, left: 4, width: 150, height: 28 };
    expect(placeCard(hole, card, view)).toEqual({ top: 100, left: 4 + 150 + 12 });
  });

  it("falls back to the left when the right side has no room", () => {
    const hole = { top: 100, left: 1000, width: 150, height: 28 };
    expect(placeCard(hole, card, view).left).toBe(1000 - 12 - 320);
  });

  it("goes below a full-width hole and stays on screen", () => {
    const hole = { top: 40, left: 0, width: 1200, height: 36 };
    const place = placeCard(hole, card, view);
    expect(place.top).toBe(40 + 36 + 12);
    expect(place.left).toBeGreaterThanOrEqual(16);
  });

  it("centres when the hole fills the screen", () => {
    const hole = { top: 0, left: 0, width: 1200, height: 800 };
    expect(placeCard(hole, card, view)).toEqual({ top: 310, left: 440 });
  });

  it("keeps a card wider than a phone screen inside the gutter", () => {
    const place = placeCard(null, { width: 400, height: 200 }, { width: 375, height: 700 });
    expect(place.left).toBe(16);
  });
});

describe("padded", () => {
  it("grows the box evenly on every side", () => {
    expect(padded({ top: 10, left: 10, width: 20, height: 20 })).toEqual({
      top: 4,
      left: 4,
      width: 32,
      height: 32,
    });
  });
});
