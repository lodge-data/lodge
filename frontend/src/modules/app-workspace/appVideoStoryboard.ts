// Keyframe storyboard for the App Workspace video pane: precomputed thumbnail
// tiles drawn the instant a seek is requested, while the exact frame decodes.
//
// This file is compiled twice: by Lodge's own build for tests, and as source
// text into every app that imports `@lodge/video` (see appVideoModule.ts). It
// therefore imports nothing and uses only syntax esbuild strips cleanly; the
// pane hands it the SDK reads it needs.
//
// Memory bound per pane: the compressed JPEG of every fine sheet (about
// 0.4-0.6 MB each, so 15-20 MB for a two-hour film), plus at most
// STORYBOARD_DECODED_SHEETS decoded fine sheets and the one decoded overview
// sheet. A decoded sheet is (columns * tileWidth) x (rows * tileHeight) x 4
// bytes, about 13 MB for a 10 x 10 grid of 240 x 135 tiles, so decoded pixels
// stay under 7 sheets (about 91 MB) however long the video is.

export type VideoStoryboardManifest =
  | {
      status: "ready";
      tileWidth: number;
      tileHeight: number;
      columns: number;
      rows: number;
      times: number[];
      sheetCount: number;
      overview: number[];
    }
  | { status: "pending" }
  | { status: "unavailable" };

export interface VideoStoryboardReads {
  getVideoStoryboard(fileId: string): Promise<VideoStoryboardManifest>;
  getVideoStoryboardSheet(fileId: string, sheet: number): Promise<{ buffer: ArrayBuffer; contentType: string }>;
}

export interface VideoStoryboardOptions {
  pollMs?: number;
  retryMs?: number;
  decode?: (blob: Blob) => Promise<ImageBitmap>;
  setTimer?: (callback: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
}

/** Where one tile sits on its sheet, in sheet pixels, and the video time it pictures. */
export interface VideoStoryboardTile {
  index: number;
  sheet: number;
  time: number;
  sx: number;
  sy: number;
  sw: number;
  sh: number;
}

export const STORYBOARD_POLL_MS = 15_000;
export const STORYBOARD_DECODED_SHEETS = 6;
const STORYBOARD_CONCURRENCY = 2;
const STORYBOARD_ATTEMPTS = 3;

/** Index of the last ascending value at or before `limit`, or -1. */
function lastAtOrBefore(count: number, valueAt: (index: number) => number, limit: number) {
  let low = 0;
  let high = count - 1;
  let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (valueAt(middle) <= limit) {
      found = middle;
      low = middle + 1;
    } else {
      high = middle - 1;
    }
  }
  return found;
}

export function createVideoStoryboard(reads: VideoStoryboardReads, options: VideoStoryboardOptions = {}) {
  const pollMs = options.pollMs ?? STORYBOARD_POLL_MS;
  const retryMs = options.retryMs ?? 2_000;
  const decode = options.decode ?? ((blob: Blob) => createImageBitmap(blob));
  const setTimer = options.setTimer ?? ((callback: () => void, ms: number) => setTimeout(callback, ms));
  const clearTimer = options.clearTimer ?? ((handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>));

  let fileId: string | null = null;
  let manifest: Extract<VideoStoryboardManifest, { status: "ready" }> | null = null;
  let disposed = false;
  // The playhead in seconds, kept before the manifest arrives too, and the
  // fine sheet holding it, which loading works outward from.
  let position = 0;
  let focus = 0;
  let manifestFailures = 0;
  const timers = new Set<unknown>();
  // Fine sheets as compressed bytes; the overview sheet is decoded once and kept.
  let blobs: (Blob | null)[] = [];
  let overview: ImageBitmap | null = null;
  const attempts = new Map<number, number>();
  const inFlight = new Set<number>();
  // Sheets waiting out the delay before their retry, so a failure cannot spin.
  const backingOff = new Set<number>();
  const decoded = new Map<number, ImageBitmap>();
  const decoding = new Map<number, Promise<ImageBitmap | null>>();
  // The newest draw request; a decode that lands later redraws only for it.
  let latest: object | null = null;

  const later = (callback: () => void, ms: number) => {
    const handle = setTimer(() => {
      timers.delete(handle);
      if (!disposed) callback();
    }, ms);
    timers.add(handle);
  };

  const perSheet = () => (manifest ? manifest.columns * manifest.rows : 1);
  const overviewSheet = () => (manifest ? manifest.sheetCount : -1);

  const slot = (index: number, sheet: number, time: number): VideoStoryboardTile => {
    const board = manifest!;
    const position = index % (board.columns * board.rows);
    return {
      index,
      sheet,
      time,
      sx: (position % board.columns) * board.tileWidth,
      sy: Math.floor(position / board.columns) * board.tileHeight,
      sw: board.tileWidth,
      sh: board.tileHeight,
    };
  };

  const tileAt = (time: number, fps = 30): VideoStoryboardTile | null => {
    if (!manifest || !Number.isFinite(time)) return null;
    const times = manifest.times;
    const index = lastAtOrBefore(times.length, (i) => times[i], time + 0.5 / fps);
    if (index < 0) return null;
    return slot(index, Math.floor(index / perSheet()), times[index]);
  };

  // The nearest overview tile at or before time, or the first one before all.
  const overviewTileAt = (time: number, fps: number): VideoStoryboardTile | null => {
    if (!manifest || !manifest.overview.length) return null;
    const { times, overview: picks } = manifest;
    const k = Math.max(lastAtOrBefore(picks.length, (pick) => times[picks[pick]], time + 0.5 / fps), 0);
    return slot(k, overviewSheet(), times[picks[k]]);
  };

  const nextSheet = (): number | null => {
    if (!manifest) return null;
    const wanted = (sheet: number) =>
      !inFlight.has(sheet) && !backingOff.has(sheet) && (attempts.get(sheet) ?? 0) < STORYBOARD_ATTEMPTS;
    if (overview === null && manifest.overview.length && wanted(overviewSheet())) return overviewSheet();
    const center = Math.min(Math.max(Math.floor(focus), 0), manifest.sheetCount - 1);
    // Outward from the position, the sheet after it before the one before it.
    for (let distance = 0; distance < manifest.sheetCount; distance++) {
      for (const sheet of [center + distance, center - distance]) {
        if (sheet < 0 || sheet >= manifest.sheetCount || blobs[sheet]) continue;
        if (wanted(sheet)) return sheet;
      }
    }
    return null;
  };

  const store = async (sheet: number, blob: Blob) => {
    if (sheet !== overviewSheet()) {
      blobs[sheet] = blob;
      return;
    }
    const bitmap = await decode(blob);
    if (disposed) bitmap.close();
    else overview = bitmap;
  };

  const pump = () => {
    while (!disposed && inFlight.size < STORYBOARD_CONCURRENCY) {
      const sheet = nextSheet();
      if (sheet === null) return;
      inFlight.add(sheet);
      reads
        .getVideoStoryboardSheet(fileId!, sheet)
        .then((response) =>
          disposed ? undefined : store(sheet, new Blob([response.buffer], { type: response.contentType || "image/jpeg" })),
        )
        .then(
          () => inFlight.delete(sheet),
          (error: unknown) => {
            inFlight.delete(sheet);
            const failures = (attempts.get(sheet) ?? 0) + 1;
            attempts.set(sheet, failures);
            if (disposed) return;
            console.warn(`Video storyboard sheet ${sheet} failed (attempt ${failures}):`, error);
            if (failures < STORYBOARD_ATTEMPTS) {
              backingOff.add(sheet);
              later(() => {
                backingOff.delete(sheet);
                pump();
              }, retryMs);
            }
          },
        )
        .then(() => pump());
    }
  };

  const fetchManifest = () => {
    reads.getVideoStoryboard(fileId!).then(
      (answer) => {
        if (disposed) return;
        manifestFailures = 0;
        if (answer.status === "pending") {
          later(fetchManifest, pollMs);
          return;
        }
        if (answer.status !== "ready" || !answer.times.length || answer.sheetCount < 1) return;
        manifest = answer;
        blobs = new Array<Blob | null>(answer.sheetCount).fill(null);
        focus = tileAt(position)?.sheet ?? 0;
        pump();
      },
      (error: unknown) => {
        if (disposed) return;
        manifestFailures++;
        console.warn(`Video storyboard could not be read (attempt ${manifestFailures}):`, error);
        if (manifestFailures < STORYBOARD_ATTEMPTS) later(fetchManifest, pollMs);
      },
    );
  };

  const remember = (sheet: number, bitmap: ImageBitmap) => {
    decoded.delete(sheet);
    decoded.set(sheet, bitmap);
    while (decoded.size > STORYBOARD_DECODED_SHEETS) {
      const [oldest, evicted] = decoded.entries().next().value!;
      decoded.delete(oldest);
      evicted.close();
    }
  };

  const decodeSheet = (sheet: number): Promise<ImageBitmap | null> => {
    const running = decoding.get(sheet);
    if (running) return running;
    const blob = blobs[sheet]!;
    const job = decode(blob).then(
      (bitmap) => {
        decoding.delete(sheet);
        if (disposed || blobs[sheet] !== blob) {
          bitmap.close();
          return null;
        }
        remember(sheet, bitmap);
        return bitmap;
      },
      (error: unknown) => {
        decoding.delete(sheet);
        console.warn(`Video storyboard sheet ${sheet} could not be decoded:`, error);
        return null;
      },
    );
    decoding.set(sheet, job);
    return job;
  };

  const paint = (canvas: HTMLCanvasElement, image: ImageBitmap, tile: VideoStoryboardTile) => {
    const context = canvas.getContext("2d", { alpha: false });
    if (!context) return false;
    if (canvas.width !== tile.sw) canvas.width = tile.sw;
    if (canvas.height !== tile.sh) canvas.height = tile.sh;
    try {
      context.drawImage(image, tile.sx, tile.sy, tile.sw, tile.sh, 0, 0, tile.sw, tile.sh);
      return true;
    } catch (error) {
      if (error instanceof DOMException && error.name === "InvalidStateError") return false;
      throw error;
    }
  };

  const setPosition = (time: number) => {
    if (!Number.isFinite(time)) return;
    position = time;
    if (!manifest) return;
    const tile = tileAt(time);
    const sheet = tile ? tile.sheet : 0;
    if (sheet === focus) return;
    focus = sheet;
    pump();
  };

  return {
    /** Start reading the storyboard of one file. A pending one is polled. */
    load(nextFileId: string) {
      if (disposed || fileId !== null) return;
      fileId = nextFileId;
      fetchManifest();
    },
    /** The playhead, in seconds: fine sheets load outward from here. */
    setPosition,
    tileAt,
    /**
     * Draw the tile nearest at or before time into canvas, sized to one tile.
     * Returns whether anything was drawn. When only a coarser tile could be
     * drawn now, the exact tile is drawn once its sheet decodes, provided this
     * is still the newest request and cancel() has not been called since.
     *
     * within: only a tile picturing a moment strictly less than this many
     * seconds from time is drawn, so a caller already showing a nearer
     * picture keeps it. onPaint receives the time of every tile drawn, now
     * or later.
     */
    draw(
      canvas: HTMLCanvasElement,
      time: number,
      fps = 30,
      { within = Infinity, onPaint }: { within?: number; onPaint?: (pictured: number) => void } = {},
    ): boolean {
      latest = null;
      if (disposed || !manifest) return false;
      setPosition(time);
      const near = (candidate: VideoStoryboardTile | null): candidate is VideoStoryboardTile =>
        !!candidate && Math.abs(candidate.time - time) < within;
      const painted = (image: ImageBitmap, drawn: VideoStoryboardTile) => {
        if (!paint(canvas, image, drawn)) return false;
        onPaint?.(drawn.time);
        return true;
      };
      const tile = tileAt(time, fps);
      const bitmap = tile ? decoded.get(tile.sheet) : undefined;
      if (tile && bitmap) {
        remember(tile.sheet, bitmap);
        if (near(tile) && painted(bitmap, tile)) return true;
      }
      const coarse = overview ? overviewTileAt(time, fps) : null;
      const drewCoarse = near(coarse) && painted(overview!, coarse);
      if (tile && blobs[tile.sheet]) {
        // Decoded either way, so the next request on this sheet is exact.
        const request = {};
        // The exact tile is never farther than the coarse one it replaces.
        if (drewCoarse) latest = request;
        void decodeSheet(tile.sheet).then((ready) => {
          if (ready && latest === request) {
            latest = null;
            painted(ready, tile);
          }
        });
      }
      return drewCoarse;
    },
    /** Drop the pending redraw: the exact frame (or playback) took over. */
    cancel() {
      latest = null;
    },
    dispose() {
      disposed = true;
      latest = null;
      timers.forEach((handle) => clearTimer(handle));
      timers.clear();
      decoded.forEach((bitmap) => bitmap.close());
      decoded.clear();
      overview?.close();
      overview = null;
      blobs = [];
      manifest = null;
    },
  };
}
