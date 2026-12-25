import { afterEach, describe, expect, it, vi } from "vitest";
import { frameAt } from "./appVideoTimeline";
import { createVideoFrameCache } from "./appVideoFrameCache";

afterEach(() => vi.unstubAllGlobals());
function fixture() {
  const allocated: HTMLCanvasElement[] = [];
  const drawImage = vi.fn();
  const canvas = () => ({ width: 0, height: 0, style: { display: "none" }, getContext: () => ({ drawImage }) }) as unknown as HTMLCanvasElement;
  vi.stubGlobal("document", { createElement: () => { const item = canvas(); allocated.push(item); return item; } });
  const video = { paused: true, seeking: false, readyState: 2, videoWidth: 1920, videoHeight: 1080 } as HTMLVideoElement;
  const display = canvas();
  return { video, display, allocated, drawImage, cache: createVideoFrameCache(video, display, frameAt) };
}

describe("decoded frame previews", () => {
  it("shows only captured frames at the same frame rate and clears on source retirement", () => {
    const { cache, display, allocated } = fixture();
    expect(cache.show(1, 30)).toBe(false);
    cache.capture(1, 30);
    expect(cache.show(1.01, 30)).toBe(true);
    expect(display.style.display).toBe("block");
    expect([display.width, display.height]).toEqual([640, 360]);
    expect(cache.show(1, 60)).toBe(false);
    cache.clear();
    const count = allocated.length;
    cache.capture(2, 30);
    expect(allocated).toHaveLength(count);
    expect(cache.show(1, 30)).toBe(false);
    expect(allocated.every(c => c.width === 0 && c.height === 0)).toBe(true);
  });

  it("leaves the picture on the display when a frame is not cached", () => {
    const { cache, display } = fixture();
    cache.capture(1, 30);
    expect(cache.show(1, 30)).toBe(true);
    expect(cache.show(2, 30)).toBe(false);
    expect(display.style.display).toBe("block");
    cache.hide();
    expect(display.style.display).toBe("none");
  });

  it("uses the player's frame tolerance for presentation timestamp noise", () => {
    const { cache } = fixture();
    cache.capture(1 / 30, 30);
    expect(cache.show((1 - 0.0005) / 30, 30)).toBe(true);
  });

  it("bounds memory to sixteen scaled frames and evicts the least recently used", () => {
    const { cache, allocated } = fixture();
    for (let i = 0; i < 16; i++) cache.capture(i, 30);
    expect(cache.show(0, 30)).toBe(true);
    cache.capture(16, 30);
    expect(cache.show(1, 30)).toBe(false);
    expect(cache.show(0, 30)).toBe(true);
    expect(cache.show(16, 30)).toBe(true);
    expect(allocated.filter(c => c.width > 0)).toHaveLength(16);
  });

  it("does not capture an undecoded, moving or playing frame", () => {
    const { cache, video, allocated } = fixture();
    for (const condition of [{ paused: false }, { paused: true, seeking: true }, { seeking: false, readyState: 1 }]) {
      Object.assign(video, condition); cache.capture(1, 30);
    }
    expect(allocated).toHaveLength(0);
    expect(cache.show(1, 30)).toBe(false);
  });

  it("falls back to the video if a frame disappears during drawing", () => {
    const { cache, drawImage, display } = fixture();
    drawImage.mockImplementation(() => { throw new DOMException("No frame", "InvalidStateError"); });
    expect(() => cache.capture(1, 30)).not.toThrow();
    expect(cache.show(1, 30)).toBe(false);
    expect(display.style.display).toBe("none");
  });
});
