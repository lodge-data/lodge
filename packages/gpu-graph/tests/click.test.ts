import { describe, expect, it } from "vitest";
import { CLICK_SLOP_PX, ClickTracker, type ClickPointer } from "../src/click.ts";

const at = (clientX: number, clientY: number, extra: Partial<ClickPointer> = {}): ClickPointer => ({
  pointerId: 1,
  button: 0,
  isPrimary: true,
  clientX,
  clientY,
  ...extra,
});

describe("ClickTracker", () => {
  it("counts a release where the press went down as a click, however long it took", () => {
    const clicks = new ClickTracker();
    clicks.down(at(10, 10));
    // No time is involved: a slow pick between press and release is fine.
    expect(clicks.up(at(10, 10))).toBe(true);
  });

  it("allows movement up to the slop and no further", () => {
    const within = new ClickTracker();
    within.down(at(0, 0));
    expect(within.up(at(CLICK_SLOP_PX, 0))).toBe(true);

    const beyond = new ClickTracker();
    beyond.down(at(0, 0));
    expect(beyond.up(at(CLICK_SLOP_PX + 1, 0))).toBe(false);
  });

  it("forgets a press that wandered off as a drag, even if it comes back", () => {
    const clicks = new ClickTracker();
    clicks.down(at(0, 0));
    clicks.move(at(2, 0));
    clicks.move(at(40, 0));
    expect(clicks.up(at(0, 0))).toBe(false);
  });

  it("keeps a press whose small moves stay within the slop", () => {
    const clicks = new ClickTracker();
    clicks.down(at(0, 0));
    clicks.move(at(2, 2));
    expect(clicks.up(at(1, 1))).toBe(true);
  });

  it("ignores moves of another pointer", () => {
    const clicks = new ClickTracker();
    clicks.down(at(0, 0));
    clicks.move(at(50, 50, { pointerId: 2 }));
    expect(clicks.up(at(0, 0))).toBe(true);
  });

  it("only clicks with the primary pointer's main button", () => {
    const right = new ClickTracker();
    right.down(at(0, 0, { button: 2 }));
    expect(right.up(at(0, 0, { button: 2 }))).toBe(false);

    const secondTouch = new ClickTracker();
    secondTouch.down(at(0, 0, { isPrimary: false }));
    expect(secondTouch.up(at(0, 0, { isPrimary: false }))).toBe(false);
  });

  it("does not click when a different pointer is released", () => {
    const clicks = new ClickTracker();
    clicks.down(at(0, 0));
    expect(clicks.up(at(0, 0, { pointerId: 2 }))).toBe(false);
  });

  it("uses a press once, and never after a cancel or without a press", () => {
    const clicks = new ClickTracker();
    expect(clicks.up(at(0, 0))).toBe(false);
    clicks.down(at(0, 0));
    expect(clicks.up(at(0, 0))).toBe(true);
    expect(clicks.up(at(0, 0))).toBe(false);

    clicks.down(at(0, 0));
    clicks.cancel();
    expect(clicks.up(at(0, 0))).toBe(false);
  });
});
