import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VideoPane, act, key, render, root, sdk, state } from "./appVideoPaneTestHarness";

describe("VideoPane storyboard scrubbing", () => {
  const board = {
    status: "ready",
    tileWidth: 240,
    tileHeight: 135,
    columns: 10,
    rows: 10,
    times: Array.from({ length: 60 }, (_, index) => index * 2),
    sheetCount: 1,
    overview: [0, 10, 20, 30, 40, 50],
  };
  type Bitmap = { close: ReturnType<typeof vi.fn> };
  let bitmaps: Bitmap[] = [];
  let context: { drawImage: ReturnType<typeof vi.fn> };
  let restore: () => void = () => {};

  beforeEach(() => {
    bitmaps = [];
    context = { drawImage: vi.fn() };
    const getContext = vi
      .spyOn(window.HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue(context as unknown as CanvasRenderingContext2D);
    (globalThis as Record<string, unknown>).createImageBitmap = vi.fn(async () => {
      const bitmap = { close: vi.fn() };
      bitmaps.push(bitmap);
      return bitmap;
    });
    sdk.getVideoStoryboard.mockResolvedValue(board);
    sdk.getVideoStoryboardSheet.mockResolvedValue({
      buffer: new Uint8Array([0xff, 0xd8, 0xff]).buffer,
      contentType: "image/jpeg",
    });
    restore = () => {
      getContext.mockRestore();
      delete (globalThis as Record<string, unknown>).createImageBitmap;
    };
  });
  afterEach(() => restore());

  // Manifest, both sheets, and the overview decode settle over a few ticks.
  async function settle() {
    for (let tick = 0; tick < 10; tick++) {
      await act(async () => {
        await Promise.resolve();
      });
    }
  }

  it("shows the keyframe tile at once and hands over to the exact frame", async () => {
    const onFrame = vi.fn();
    const { video, pane, host } = await render({ fileId: "f", fps: 25, onFrame });
    await settle();
    expect(sdk.getVideoStoryboard).toHaveBeenCalledWith("f");
    expect(sdk.getVideoStoryboardSheet.mock.calls.map(([, sheet]) => sheet).sort()).toEqual([0, 1]);

    state(video!).seeking = true;
    await key(pane, "l");
    const preview = host.querySelector("canvas")!;
    expect(preview.style.display).toBe("block");
    expect([preview.width, preview.height]).toEqual([240, 135]);
    // Overview slot 0 (tile 0 at 0 s) is the nearest coarse tile to 5 s and
    // shows first; once the fine sheet decodes, the exact tile (tile 2 at
    // 4 s) replaces it.
    const sources = context.drawImage.mock.calls.map((call) => call.slice(1, 3));
    expect(sources.slice(-2)).toEqual([[0, 0], [480, 0]]);
    expect(onFrame).toHaveBeenLastCalledWith(expect.objectContaining({ time: 5 }));
    expect(host.textContent).toContain("0:05.00");
    // The next request on that sheet is drawn exactly and synchronously.
    await key(pane, "l");
    expect(context.drawImage.mock.calls.at(-1)!.slice(1, 3)).toEqual([1200, 0]);

    await act(async () => {
      state(video!).seeking = false;
      video!.dispatchEvent(new Event("seeked"));
    });
    expect(video!.currentTime).toBeCloseTo(10);
    expect(preview.style.display).toBe("none");
  });

  it("retires the tile when playback starts and keeps seeks exact while playing", async () => {
    const { video, pane, host } = await render({ fileId: "f", fps: 25 });
    await settle();
    state(video!).seeking = true;
    await key(pane, "l");
    const preview = host.querySelector("canvas")!;
    expect(preview.style.display).toBe("block");
    await act(async () => {
      await video!.play();
    });
    expect(preview.style.display).toBe("none");
    await key(pane, "l");
    expect(preview.style.display).toBe("none");
  });

  it("behaves as before while the storyboard is still being built", async () => {
    sdk.getVideoStoryboard.mockResolvedValue({ status: "pending" });
    const { video, pane, host } = await render({ fileId: "f", fps: 25 });
    await settle();
    state(video!).seeking = true;
    await key(pane, "l");
    expect(host.querySelector("canvas")!.style.display).toBe("none");
    expect(sdk.getVideoStoryboardSheet).not.toHaveBeenCalled();
  });

  it("releases the storyboard when the file changes", async () => {
    const { pane } = await render({ fileId: "f", fps: 25 });
    await settle();
    await key(pane, "l");
    await settle();
    // The overview and the decoded fine sheet.
    const held = bitmaps.slice();
    expect(held).toHaveLength(2);
    await act(async () => {
      root!.render(React.createElement(VideoPane, { fileId: "g", fps: 25 }));
    });
    expect(held.map((bitmap) => bitmap.close.mock.calls.length)).toEqual([1, 1]);
    await settle();
    expect(sdk.getVideoStoryboard).toHaveBeenLastCalledWith("g");
  });

  it("seeks once per animation frame while the scrubber is dragged", async () => {
    const frames: FrameRequestCallback[] = [];
    const requestFrame = vi.fn((callback: FrameRequestCallback) => frames.push(callback));
    const originalFrame = globalThis.requestAnimationFrame;
    globalThis.requestAnimationFrame = requestFrame as unknown as typeof requestAnimationFrame;
    try {
      const { video, host } = await render({ fileId: "f" });
      await act(async () => {
        video!.dispatchEvent(new Event("durationchange"));
      });
      const slider = host.querySelector('[role="slider"]') as HTMLElement;
      slider.getBoundingClientRect = () => ({ left: 0, width: 120 }) as DOMRect;
      slider.setPointerCapture = () => undefined;
      const pointer = (type: string, clientX: number) =>
        act(async () => {
          slider.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX, buttons: 1 }));
        });

      await pointer("pointerdown", 10);
      expect(video!.currentTime).toBeCloseTo(10);
      await pointer("pointermove", 20);
      await pointer("pointermove", 30);
      await pointer("pointermove", 40);
      expect(video!.currentTime).toBeCloseTo(10);
      expect(requestFrame).toHaveBeenCalledTimes(1);
      await act(async () => frames.shift()!(0));
      expect(video!.currentTime).toBeCloseTo(40);
      expect(host.querySelector('[role="tooltip"]')?.textContent).toBe("0:40.00");
    } finally {
      globalThis.requestAnimationFrame = originalFrame;
    }
  });
});
