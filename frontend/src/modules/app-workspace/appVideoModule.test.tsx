import * as React from "react";
import { describe, expect, it, vi } from "vitest";
import { VideoPane, act, key, render, root, sdk, state } from "./appVideoPaneTestHarness";
import { timeOfFrame } from "./appVideoTimeline";

describe("VideoPane", () => {
  it("plays a file from a minted playback URL", async () => {
    const { video } = await render({ fileId: "file-1" });

    expect(sdk.getMediaUrl).toHaveBeenCalledWith("file-1");
    expect(video?.getAttribute("src")).toBe("http://lodge.test/api/media/m1.token");
    expect(video?.preload).toBe("auto");
  });

  it("plays a registered video's source file", async () => {
    sdk.getVideo.mockResolvedValue({ source_file_id: "source-file" });

    await render({ videoId: "video-1" });

    expect(sdk.getVideo).toHaveBeenCalledWith("video-1");
    expect(sdk.getMediaUrl).toHaveBeenCalledWith("source-file");
  });

  it("steps exactly one frame at the given rate and reports it", async () => {
    const onFrame = vi.fn();
    const { video, pane } = await render({ fileId: "f", fps: 25, onFrame });
    await act(async () => {
      video!.currentTime = timeOfFrame(10, 25, 120);
    });

    await key(pane, ".");
    expect(video!.currentTime).toBeCloseTo(timeOfFrame(11, 25, 120));
    await key(pane, "ArrowLeft");
    await key(pane, "ArrowLeft");
    expect(video!.currentTime).toBeCloseTo(timeOfFrame(9, 25, 120));
    expect(onFrame).toHaveBeenLastCalledWith(
      expect.objectContaining({ frame: 9, fps: 25, fpsSource: "prop", paused: true }),
    );
  });

  it("keeps stepping from the pending seek while the engine still reports the old time", async () => {
    const { video, pane } = await render({ fileId: "f", fps: 25 });
    await act(async () => {
      video!.currentTime = timeOfFrame(10, 25, 120);
    });
    // WebKit: a seek is in flight and currentTime has not moved yet.
    state(video!).seeking = true;
    const stale = state(video!).currentTime;
    await key(pane, ".");
    state(video!).currentTime = stale;
    await key(pane, ".");

    // No second decoder restart until the first frame settles.
    expect(video!.currentTime).toBeCloseTo(stale);
    await act(async () => {
      state(video!).seeking = false;
      video!.dispatchEvent(new Event("seeked"));
    });
    expect(video!.currentTime).toBeCloseTo(timeOfFrame(12, 25, 120));
  });

  it("reports the cached frame during a pending seek and retires it after a playback failure", async () => {
    const context = { drawImage: vi.fn() } as unknown as CanvasRenderingContext2D;
    const draw = vi.spyOn(window.HTMLCanvasElement.prototype, "getContext").mockReturnValue(context);
    try {
      const onFrame = vi.fn();
      const { video, pane, host } = await render({ fileId: "f", fps: 25, onFrame });
      await act(async () => {
        state(video!).readyState = 2;
        video!.currentTime = 25;
        video!.currentTime = 30;
      });
      expect(context.drawImage).toHaveBeenCalledTimes(2);
      state(video!).seeking = true;
      await key(pane, "j");
      const preview = host.querySelector("canvas")!;
      expect(preview.style.display).toBe("block");
      expect(video!.currentTime).toBe(30);
      expect(onFrame).toHaveBeenLastCalledWith(expect.objectContaining({ time: 25 }));
      sdk.getMediaUrl.mockRejectedValue(new Error("Playback access refused"));
      await act(async () => { video!.dispatchEvent(new Event("error")); });
      expect(preview.style.display).toBe("none");
      expect(preview.width).toBe(0);
      expect(host.textContent).toContain("Playback access refused");
    } finally { draw.mockRestore(); }
  });

  it("scrubs to the nearest picture instead of a keyframe tile behind a sharper frame", async () => {
    // Tiles two seconds apart; sheet 0 holds them all and sheet 1 is the overview.
    sdk.getVideoStoryboard.mockResolvedValue({
      status: "ready", tileWidth: 240, tileHeight: 135, columns: 10, rows: 10,
      times: Array.from({ length: 60 }, (_, index) => index * 2), sheetCount: 1, overview: [0],
    });
    sdk.getVideoStoryboardSheet.mockImplementation(async (_file: string, sheet: number) => ({
      buffer: new TextEncoder().encode(`sheet-${sheet}`).buffer, contentType: "image/jpeg",
    }));
    vi.stubGlobal("createImageBitmap", async (blob: Blob) => ({ sheet: await blob.text(), close: vi.fn() }));
    const drawImage = vi.fn();
    const draw = vi.spyOn(window.HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D);
    try {
      const onFrame = vi.fn();
      const ref = React.createRef<{ seek(time: number): void }>();
      const { video, host } = await render({ fileId: "f", fps: 25, onFrame, ref });
      const preview = host.querySelector("canvas")!;
      const tilesDrawn = () => drawImage.mock.calls.filter(([image]) => image?.sheet === "sheet-0").length;
      // The element shows a sharp frame at 3.6 s, then a decode stays in flight.
      await act(async () => { video!.currentTime = 3.6; });
      state(video!).seeking = true;

      // The tile at or before 3.9 s pictures 2 s: farther than the frame on screen.
      await act(async () => { ref.current!.seek(3.9); });
      expect(preview.style.display).toBe("none");
      expect(drawImage).not.toHaveBeenCalled();

      // At 4.5 s the 4 s tile is nearer than the 3.6 s frame, so it stands in.
      await act(async () => { ref.current!.seek(4.5); });
      expect(preview.style.display).toBe("block");
      expect(tilesDrawn()).toBe(1);

      // At 5.3 s that same tile is still the nearest picture: it stays up, untouched.
      await act(async () => { ref.current!.seek(5.3); });
      expect(preview.style.display).toBe("block");
      expect(tilesDrawn()).toBe(1);
      expect(onFrame).toHaveBeenLastCalledWith(expect.objectContaining({ time: 5.3 }));

      // An intermediate decode lands at 5.0 s, nearer than the tile: it replaces the tile.
      onFrame.mockClear();
      await act(async () => {
        state(video!).currentTime = 5;
        video!.dispatchEvent(new Event("seeked"));
      });
      expect(onFrame.mock.calls.map(([frame]) => frame.time)).toEqual([5, 5.3]);
      expect(preview.style.display).toBe("none");
      expect(video!.currentTime).toBeCloseTo(5.3);
    } finally {
      draw.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it("does not loop when the media engine settles on a different frame", async () => {
    const onFrame = vi.fn();
    const { video, pane } = await render({ fileId: "f", fps: 25, onFrame });
    let writes = 0;
    Object.defineProperty(video, "currentTime", {
      configurable: true,
      get: () => 0,
      set: () => { writes++; video!.dispatchEvent(new Event("seeked")); },
    });
    await key(pane, ".");
    expect(writes).toBe(1);
    expect(onFrame).toHaveBeenLastCalledWith(expect.objectContaining({ time: 0 }));
  });

  it("jumps between events by keyboard and by clicking a marker", async () => {
    const onEventSelect = vi.fn();
    const events = [
      { id: "p1", time: 10, label: "Possession 1" },
      { id: "p2", time: 30, label: "Possession 2" },
    ];
    const { video, pane, host } = await render({ fileId: "f", events, onEventSelect });

    await key(pane, "]");
    expect(video!.currentTime).toBeCloseTo(10);
    expect(onEventSelect).toHaveBeenLastCalledWith(events[0]);
    const marker = host.querySelector('[aria-label="Possession 2 at 0:30.00"]') as HTMLButtonElement;
    await act(async () => marker.click());
    expect(video!.currentTime).toBeCloseTo(30);
    expect(onEventSelect).toHaveBeenLastCalledWith(events[1]);
    await key(pane, "[");
    expect(video!.currentTime).toBeCloseTo(10);
  });

  it("draws an overlay only on the frames it covers", async () => {
    const overlays = [
      {
        time: 5,
        shapes: [{ kind: "box", x: 0.1, y: 0.2, width: 0.3, height: 0.4, label: "ball" }],
      },
    ];
    const { video, host } = await render({ fileId: "f", fps: 30, overlays });

    expect(host.querySelector("rect")).toBeNull();
    await act(async () => {
      video!.currentTime = 5.01;
    });
    expect(host.querySelector("rect")?.getAttribute("width")).toBe("0.3");
    expect(host.textContent).toContain("ball");
    await act(async () => {
      video!.currentTime = 6;
    });
    expect(host.querySelector("rect")).toBeNull();
  });

  it("seeks when seekTo changes, once per value", async () => {
    const { video } = await render({ fileId: "f", seekTo: 42 });
    expect(video!.currentTime).toBeCloseTo(42);
    await act(async () => {
      video!.currentTime = 50;
    });
    await act(async () => {
      root!.render(React.createElement(VideoPane, { fileId: "f", seekTo: 42, fps: 25 }));
    });
    expect(video!.currentTime).toBeCloseTo(50);
  });

  it("re-mints once after a media error and keeps the viewer's place", async () => {
    const { video } = await render({ fileId: "f" });
    await act(async () => {
      video!.currentTime = 64;
    });

    await act(async () => {
      video!.dispatchEvent(new Event("error"));
    });
    expect(sdk.getMediaUrl).toHaveBeenCalledTimes(2);
    await act(async () => {
      video!.currentTime = 0;
      video!.dispatchEvent(new Event("loadedmetadata"));
    });
    expect(video!.currentTime).toBeCloseTo(64);
  });

  it("reports a file that cannot be played after the retry", async () => {
    const onError = vi.fn();
    const { video, host } = await render({ fileId: "f", onError });

    await act(async () => {
      video!.dispatchEvent(new Event("error"));
    });
    await act(async () => {
      state(video!).error = { code: 4 };
      video!.dispatchEvent(new Event("error"));
    });
    expect(onError).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("cannot be played");
  });

  it("shows why when a playback URL cannot be minted", async () => {
    sdk.getMediaUrl.mockRejectedValue(new Error("Only audio and video files can be played"));
    const onError = vi.fn();

    const { host } = await render({ fileId: "f", onError });

    expect(onError).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[role="alert"]')?.textContent).toBe(
      "Only audio and video files can be played",
    );
  });
});
