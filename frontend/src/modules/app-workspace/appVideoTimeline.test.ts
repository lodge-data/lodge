import { describe, expect, it } from "vitest";
import {
  adjacentEvent,
  clampTime,
  containedRect,
  estimateFrameRate,
  formatVideoClock,
  frameAt,
  indexOverlays,
  overlaysAt,
  shapeAnchor,
  sortEvents,
  stepTime,
  timeOfFrame,
} from "./appVideoTimeline";

describe("video frame arithmetic", () => {
  it("keeps a presentation timestamp with float noise in its own frame", () => {
    expect(frameAt(1 / 30, 30)).toBe(1);
    expect(frameAt(0.033333332, 30)).toBe(1);
    expect(frameAt(1001 / 30000, 29.97)).toBe(1);
    expect(frameAt(0, 30)).toBe(0);
  });

  it("seeks to the middle of a frame so the browser cannot land on a neighbour", () => {
    expect(timeOfFrame(10, 25, 100)).toBeCloseTo(10.5 / 25);
    expect(frameAt(timeOfFrame(10, 25, 100), 25)).toBe(10);
  });

  it("steps whole frames from the frame on screen and stays inside the video", () => {
    const start = timeOfFrame(100, 30, 60);
    expect(frameAt(stepTime(start, 1, 30, 60), 30)).toBe(101);
    expect(frameAt(stepTime(start, -3, 30, 60), 30)).toBe(97);
    expect(stepTime(0, -1, 30, 60)).toBeCloseTo(0.5 / 30);
    expect(stepTime(59.99, 5, 30, 60)).toBeLessThan(60);
    expect(clampTime(Number.NaN, 30, 60)).toBe(0);
    expect(clampTime(90, 30, Number.NaN)).toBe(90);
  });
});

describe("frame rate measurement", () => {
  const samples = (fps: number, count: number, drops: number[] = []) => {
    const out: [number, number][] = [];
    let presented = 0;
    for (let frame = 0; frame < count; frame += 1) {
      if (drops.includes(frame)) continue;
      presented += 1;
      out.push([frame / fps, presented]);
    }
    return out;
  };

  it("waits for enough consecutive frames", () => {
    expect(estimateFrameRate(samples(30, 5))).toBeNull();
  });

  it("snaps to the standard rate the encoder used", () => {
    expect(estimateFrameRate(samples(29.97, 40))).toBe(29.97);
    expect(estimateFrameRate(samples(59.94, 40))).toBe(59.94);
    expect(estimateFrameRate(samples(25, 40))).toBe(25);
  });

  it("is not pulled off by occasional dropped frames", () => {
    // A dropped frame doubles one interval while the presented count still
    // advances by one; the median keeps those outliers from moving the rate.
    const dropped = samples(30, 40, [10, 20, 30]).map(
      ([time], index): [number, number] => [time, index + 1],
    );
    expect(estimateFrameRate(dropped)).toBe(30);
  });
});

describe("events and overlays", () => {
  const events = sortEvents([
    { id: "b", time: 20 },
    { id: "a", time: 5, label: "first" },
    { id: "bad", time: Number.NaN },
    { id: "c", time: 40, end: 48 },
  ]);

  it("orders events and drops ones without a time", () => {
    expect(events.map((event) => event.id)).toEqual(["a", "b", "c"]);
  });

  it("finds the next and previous event, never the one under the playhead", () => {
    expect(adjacentEvent(events, 20, 1, 0.01)?.id).toBe("c");
    expect(adjacentEvent(events, 20, -1, 0.01)?.id).toBe("a");
    expect(adjacentEvent(events, 41, 1, 0.01)).toBeNull();
    expect(adjacentEvent(events, 1, -1, 0.01)).toBeNull();
  });

  it("shows a point overlay on its frame and a span for its whole range", () => {
    const index = indexOverlays([
      { time: 10, shapes: [{ kind: "point", x: 0.5, y: 0.5 }] },
      { time: 12, end: 15, shapes: [{ kind: "box", x: 0, y: 0, width: 1, height: 1 }] },
      { time: 30, shapes: [] },
    ]);
    expect(overlaysAt(index, 10.01, 30)).toHaveLength(1);
    expect(overlaysAt(index, 9.99, 30)).toHaveLength(0);
    expect(overlaysAt(index, 10.1, 30)).toHaveLength(0);
    expect(overlaysAt(index, 14, 30).map((overlay) => overlay.time)).toEqual([12]);
    expect(overlaysAt(index, 15.02, 30).map((overlay) => overlay.time)).toEqual([12]);
    expect(overlaysAt(index, 15.5, 30)).toHaveLength(0);
  });

  it("finds overlays among many without scanning all of them", () => {
    const many = Array.from({ length: 50_000 }, (_, frame) => ({
      time: frame / 30,
      shapes: [{ kind: "point" as const, x: 0.1, y: 0.1 }],
    }));
    const index = indexOverlays(many);
    const found = overlaysAt(index, timeOfFrame(31_234, 30, 10_000), 30);
    expect(found).toHaveLength(1);
    expect(frameAt(found[0].time, 30)).toBe(31_234);
  });
});

describe("layout and clock", () => {
  it("places overlays on the letterboxed picture, not the element", () => {
    const rect = containedRect(1000, 1000, 1920, 1080);
    expect(rect.left).toBeCloseTo(0);
    expect(rect.top).toBeCloseTo(218.75);
    expect(rect.width).toBeCloseTo(1000);
    expect(rect.height).toBeCloseTo(562.5);
    expect(containedRect(0, 0, 1920, 1080)).toEqual({ left: 0, top: 0, width: 0, height: 0 });
  });

  it("formats to hundredths with hours only when needed", () => {
    expect(formatVideoClock(0)).toBe("0:00.00");
    expect(formatVideoClock(75.456)).toBe("1:15.45");
    expect(formatVideoClock(3723.4)).toBe("1:02:03.40");
    expect(formatVideoClock(Number.NaN)).toBe("0:00.00");
  });
});

describe("overlay labels", () => {
  it("anchor at a shape's first point and skip shapes without one", () => {
    expect(shapeAnchor({ kind: "box", x: 0.1, y: 0.2, width: 0.3, height: 0.4 })).toEqual([0.1, 0.2]);
    expect(shapeAnchor({ kind: "line", x1: 0.5, y1: 0.6, x2: 1, y2: 1 })).toEqual([0.5, 0.6]);
    expect(shapeAnchor({ kind: "polygon", points: [[0.7, 0.8], [0, 0]] })).toEqual([0.7, 0.8]);
    expect(shapeAnchor({ kind: "polygon", points: [] })).toBeNull();
  });
});
