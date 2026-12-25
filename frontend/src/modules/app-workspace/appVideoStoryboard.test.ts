import { afterEach, describe, expect, it, vi } from "vitest";
import {
  STORYBOARD_DECODED_SHEETS,
  createVideoStoryboard,
  type VideoStoryboardManifest,
} from "./appVideoStoryboard";

type Bitmap = ImageBitmap & { sheet: string; close: ReturnType<typeof vi.fn> };

// 250 tiles two seconds apart: sheets 0 and 1 hold 100 each, sheet 2 holds
// the last 50, and sheet 3 is the overview.
const READY: Extract<VideoStoryboardManifest, { status: "ready" }> = {
  status: "ready",
  tileWidth: 240,
  tileHeight: 135,
  columns: 10,
  rows: 10,
  times: Array.from({ length: 250 }, (_, index) => 10 + index * 2),
  sheetCount: 3,
  overview: [0, 50, 100, 150, 200, 249],
};

function fixture(manifests: VideoStoryboardManifest[] = [READY], sheets = READY.sheetCount + 1) {
  const timers: { callback: () => void; ms: number }[] = [];
  const bitmaps: Bitmap[] = [];
  const answers = manifests.slice();
  const reads = {
    getVideoStoryboard: vi.fn(async () => answers.length > 1 ? answers.shift()! : answers[0]),
    getVideoStoryboardSheet: vi.fn(async (_file: string, sheet: number) => {
      if (sheet >= sheets) throw new Error("missing sheet");
      return { buffer: new TextEncoder().encode(`sheet-${sheet}`).buffer, contentType: "image/jpeg" };
    }),
  };
  const decode = vi.fn(async (blob: Blob) => {
    const bitmap = { sheet: await blob.text(), close: vi.fn() } as unknown as Bitmap;
    bitmaps.push(bitmap);
    return bitmap;
  });
  const board = createVideoStoryboard(reads, {
    decode,
    setTimer: (callback, ms) => {
      const timer = { callback, ms };
      timers.push(timer);
      return timer;
    },
    clearTimer: (handle) => timers.splice(timers.indexOf(handle as (typeof timers)[number]), 1),
  });
  const drawImage = vi.fn();
  const canvas = { width: 0, height: 0, getContext: () => ({ drawImage }) } as unknown as HTMLCanvasElement;
  return { board, reads, decode, bitmaps, timers, canvas, drawImage };
}

async function flush() {
  for (let tick = 0; tick < 20; tick++) await Promise.resolve();
}

afterEach(() => vi.restoreAllMocks());

describe("video storyboard", () => {
  it("maps times to tiles across sheet boundaries", async () => {
    const { board } = fixture();
    board.load("file");
    await flush();
    expect(board.tileAt(9.9)).toBeNull();
    expect(board.tileAt(10)).toMatchObject({ index: 0, sheet: 0, time: 10, sx: 0, sy: 0, sw: 240, sh: 135 });
    // Half a frame early still counts as the tile's own frame.
    expect(board.tileAt(12 - 0.01, 30)).toMatchObject({ index: 1, sx: 240 });
    expect(board.tileAt(13.9)).toMatchObject({ index: 1, time: 12 });
    expect(board.tileAt(10 + 99 * 2)).toMatchObject({ index: 99, sheet: 0, sx: 9 * 240, sy: 9 * 135 });
    expect(board.tileAt(10 + 100 * 2)).toMatchObject({ index: 100, sheet: 1, sx: 0, sy: 0 });
    expect(board.tileAt(10 + 123 * 2)).toMatchObject({ index: 123, sheet: 1, sx: 3 * 240, sy: 2 * 135 });
    expect(board.tileAt(100_000)).toMatchObject({ index: 249, sheet: 2, sx: 9 * 240, sy: 4 * 135 });
  });

  it("loads the overview first, then sheets outward from the position, two at a time", async () => {
    const { board, reads } = fixture();
    let active = 0;
    let peak = 0;
    const order: number[] = [];
    const original = reads.getVideoStoryboardSheet.getMockImplementation()!;
    reads.getVideoStoryboardSheet.mockImplementation(async (file, sheet) => {
      order.push(sheet);
      peak = Math.max(peak, ++active);
      await flush();
      active--;
      return original(file, sheet);
    });
    // A position known before the manifest arrives steers the first request.
    board.setPosition(10 + 210 * 2);
    board.load("file");
    await flush();
    await flush();
    expect(order).toEqual([3, 2, 1, 0]);
    expect(peak).toBe(2);
  });

  it("re-centres what loads next when the playhead moves", async () => {
    const { board, reads } = fixture();
    const original = reads.getVideoStoryboardSheet.getMockImplementation()!;
    const release: (() => void)[] = [];
    reads.getVideoStoryboardSheet.mockImplementation(
      (file, sheet) => new Promise((resolve) => release.push(() => resolve(original(file, sheet)))),
    );
    board.load("file");
    await flush();
    expect(reads.getVideoStoryboardSheet.mock.calls.map(([, sheet]) => sheet)).toEqual([3, 0]);
    board.setPosition(10 + 240 * 2);
    release.shift()!();
    await flush();
    expect(reads.getVideoStoryboardSheet.mock.calls.map(([, sheet]) => sheet)).toEqual([3, 0, 2]);
  });

  it("draws the overview tile, then the exact tile once its sheet decodes", async () => {
    const { board, canvas, drawImage } = fixture();
    board.load("file");
    await flush();
    // 31 s is tile 10 on sheet 0; the nearest overview tile is slot 0 (tile 0).
    expect(board.draw(canvas, 31)).toBe(true);
    expect([canvas.width, canvas.height]).toEqual([240, 135]);
    expect(drawImage).toHaveBeenLastCalledWith(
      expect.objectContaining({ sheet: "sheet-3" }), 0, 0, 240, 135, 0, 0, 240, 135,
    );
    await flush();
    expect(drawImage).toHaveBeenLastCalledWith(
      expect.objectContaining({ sheet: "sheet-0" }), 0, 135, 240, 135, 0, 0, 240, 135,
    );
    // Before every tile, the first overview tile stands in.
    expect(board.draw(canvas, 1)).toBe(true);
    expect(drawImage.mock.calls.at(-1)!.slice(1, 3)).toEqual([0, 0]);
  });

  it("draws only a tile strictly nearer than within and reports each tile it paints", async () => {
    const { board, canvas, drawImage } = fixture();
    board.load("file");
    await flush();
    const onPaint = vi.fn();
    // 31 s: the exact tile pictures 30 s (sheet not decoded yet), the overview 10 s.
    expect(board.draw(canvas, 31, 30, { within: 0.5, onPaint })).toBe(false);
    await flush();
    expect(drawImage).not.toHaveBeenCalled();
    expect(onPaint).not.toHaveBeenCalled();
    // The sheet decoded anyway, so a looser limit paints the exact tile at once.
    expect(board.draw(canvas, 31, 30, { within: 1, onPaint })).toBe(false);
    expect(board.draw(canvas, 31, 30, { within: 1.5, onPaint })).toBe(true);
    expect(onPaint.mock.calls).toEqual([[30]]);
    expect(drawImage).toHaveBeenLastCalledWith(
      expect.objectContaining({ sheet: "sheet-0" }), 0, 135, 240, 135, 0, 0, 240, 135,
    );
  });

  it("reports the coarse tile and then the exact one that replaces it", async () => {
    const { board, canvas } = fixture();
    board.load("file");
    await flush();
    const onPaint = vi.fn();
    expect(board.draw(canvas, 31, 30, { onPaint })).toBe(true);
    await flush();
    expect(onPaint.mock.calls).toEqual([[10], [30]]);
  });

  it("skips the late exact redraw once the request is superseded or cancelled", async () => {
    const { board, canvas, drawImage } = fixture();
    board.load("file");
    await flush();
    board.draw(canvas, 31);
    board.cancel();
    await flush();
    expect(drawImage).toHaveBeenCalledTimes(1);
    expect(board.draw(canvas, 31)).toBe(true);
    expect(drawImage.mock.calls.at(-1)![0]).toMatchObject({ sheet: "sheet-0" });
  });

  it("returns false when nothing is loaded yet", () => {
    const { board, canvas, drawImage } = fixture();
    board.load("file");
    expect(board.draw(canvas, 31)).toBe(false);
    expect(drawImage).not.toHaveBeenCalled();
  });

  it(`keeps at most ${STORYBOARD_DECODED_SHEETS} decoded fine sheets and closes the evicted one`, async () => {
    const times = Array.from({ length: 800 }, (_, index) => index);
    const { board, canvas, bitmaps } = fixture([{ ...READY, times, sheetCount: 8, overview: [0] }], 9);
    board.load("file");
    await flush();
    for (let sheet = 0; sheet < 8; sheet++) {
      board.draw(canvas, sheet * 100);
      await flush();
    }
    const fine = bitmaps.filter((bitmap) => bitmap.sheet !== "sheet-8");
    expect(fine.map((bitmap) => bitmap.sheet)).toEqual([0, 1, 2, 3, 4, 5, 6, 7].map((s) => `sheet-${s}`));
    expect(fine.map((bitmap) => bitmap.close.mock.calls.length)).toEqual([1, 1, 0, 0, 0, 0, 0, 0]);
    expect(bitmaps.find((bitmap) => bitmap.sheet === "sheet-8")!.close).not.toHaveBeenCalled();
  });

  it("polls a pending storyboard until it is ready, and stops when disposed", async () => {
    const { board, reads, timers } = fixture([{ status: "pending" }, { status: "pending" }, READY]);
    board.load("file");
    await flush();
    expect(timers.map((timer) => timer.ms)).toEqual([15_000]);
    timers.shift()!.callback();
    await flush();
    timers.shift()!.callback();
    await flush();
    expect(reads.getVideoStoryboard).toHaveBeenCalledTimes(3);
    expect(board.tileAt(10)).not.toBeNull();

    const pending = fixture([{ status: "pending" }]);
    pending.board.load("file");
    await flush();
    expect(pending.timers).toHaveLength(1);
    pending.board.dispose();
    expect(pending.timers).toHaveLength(0);
  });

  it("does nothing for an unavailable storyboard", async () => {
    const { board, reads, timers, canvas } = fixture([{ status: "unavailable" }]);
    board.load("file");
    await flush();
    expect(reads.getVideoStoryboardSheet).not.toHaveBeenCalled();
    expect(timers).toHaveLength(0);
    expect(board.tileAt(10)).toBeNull();
    expect(board.draw(canvas, 10)).toBe(false);
  });

  it("retries a failed sheet after a delay and gives up after three attempts", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const { board, reads, timers } = fixture([READY], 3);
    board.load("file");
    await flush();
    for (let attempt = 0; attempt < 2; attempt++) {
      expect(timers).toHaveLength(1);
      timers.shift()!.callback();
      await flush();
    }
    expect(timers).toHaveLength(0);
    const overviewCalls = reads.getVideoStoryboardSheet.mock.calls.filter(([, sheet]) => sheet === 3);
    expect(overviewCalls).toHaveLength(3);
  });

  it("closes every bitmap and ignores late sheets after dispose", async () => {
    const { board, canvas, bitmaps } = fixture();
    board.load("file");
    await flush();
    board.draw(canvas, 31);
    await flush();
    board.dispose();
    expect(bitmaps.every((bitmap) => bitmap.close.mock.calls.length === 1)).toBe(true);
    expect(board.draw(canvas, 31)).toBe(false);
    expect(board.tileAt(31)).toBeNull();
  });
});
