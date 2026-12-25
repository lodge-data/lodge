import { describe, expect, it } from "vitest";
import { isEmbeddedRendererWindow } from "./appNetworkEmbedSource";

/**
 * `isEmbeddedRendererWindow` only reads `length` and the indexed frame
 * properties, which is exactly the slice of a `Window` that stays readable
 * across an opaque-origin boundary. Plain objects stand in for those windows.
 */
function windowWithFrames(...frames: object[]): Window {
  const target: Record<string | number, unknown> = { length: frames.length };
  frames.forEach((frame, index) => {
    target[index] = frame;
  });
  return target as unknown as Window;
}

describe("isEmbeddedRendererWindow", () => {
  it("accepts a renderer frame nested inside the app preview", () => {
    const renderer = {};
    expect(
      isEmbeddedRendererWindow(renderer as Window, windowWithFrames(renderer)),
    ).toBe(true);
  });

  it("accepts a renderer that is not the first frame", () => {
    const renderer = {};
    expect(
      isEmbeddedRendererWindow(
        renderer as Window,
        windowWithFrames({}, {}, renderer),
      ),
    ).toBe(true);
  });

  it("rejects the app document itself", () => {
    // The regression this guards: generated app code picks its own embed id,
    // so it can post READY for a mounted id before the real renderer loads and
    // claim the bridge port, which proxies authenticated project API calls.
    const appWindow = windowWithFrames();
    expect(isEmbeddedRendererWindow(appWindow, appWindow)).toBe(false);
  });

  it("rejects a window that is not a frame of the app preview", () => {
    expect(
      isEmbeddedRendererWindow({} as Window, windowWithFrames({}, {})),
    ).toBe(false);
  });

  it("rejects a missing source or a preview that has not mounted", () => {
    const renderer = {};
    expect(isEmbeddedRendererWindow(null, windowWithFrames(renderer))).toBe(
      false,
    );
    expect(isEmbeddedRendererWindow(renderer as Window, null)).toBe(false);
    expect(isEmbeddedRendererWindow(renderer as Window, undefined)).toBe(false);
  });
});
