// Frame, overlay and event arithmetic for the App Workspace video pane.
//
// This file is compiled twice: by Lodge's own build for tests, and as source
// text into every app that imports `@lodge/video` (see appVideoModule.ts). It
// therefore imports nothing and uses only syntax esbuild strips cleanly.

/** A moment or span on the video's own clock, in seconds from its start. */
export interface VideoPaneEvent {
  id: string;
  time: number;
  end?: number | null;
  label?: string;
  color?: string;
}

/** Overlay geometry in coordinates of the video frame: 0..1 on both axes. */
export type VideoPaneShape =
  | { kind: "box"; x: number; y: number; width: number; height: number; label?: string; color?: string }
  | { kind: "line"; x1: number; y1: number; x2: number; y2: number; label?: string; color?: string }
  | { kind: "point"; x: number; y: number; label?: string; color?: string }
  | { kind: "polygon"; points: [number, number][]; label?: string; color?: string };

/** Shapes drawn while the playhead is at `time`, or anywhere in time..end. */
export interface VideoPaneOverlay {
  time: number;
  end?: number | null;
  shapes: VideoPaneShape[];
}

export interface IndexedOverlays {
  sorted: VideoPaneOverlay[];
  /** The longest time..end span, so a lookup knows how far back to scan. */
  maxSpan: number;
}

/** Frame rates encoders actually produce; a measurement snaps to the nearest. */
const STANDARD_FRAME_RATES = [
  23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60, 100, 119.88, 120,
];
export const ASSUMED_FRAME_RATE = 30;
// A presentation timestamp k/fps can arrive as k/fps minus float noise; one
// thousandth of a frame keeps it in frame k rather than k-1.
const FRAME_EPSILON = 1e-3;

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function validFrameRate(value: unknown): value is number {
  return finite(value) && value >= 1 && value <= 1_000;
}

/** The index of the frame on screen at `time`. */
export function frameAt(time: number, fps: number): number {
  return Math.max(0, Math.floor(time * fps + FRAME_EPSILON));
}

/**
 * Where to seek so frame `frame` is the one shown. The middle of the frame,
 * not its edge: a seek to an exact boundary may land on either neighbour.
 */
export function timeOfFrame(frame: number, fps: number, duration: number): number {
  return clampTime((Math.max(0, frame) + 0.5) / fps, fps, duration);
}

export function clampTime(time: number, fps: number, duration: number): number {
  if (!finite(time)) return 0;
  const last = finite(duration) && duration > 0 ? Math.max(0, duration - 0.5 / fps) : Infinity;
  return Math.min(Math.max(0, time), last);
}

/** The seek target `frames` frames away from the one shown at `time`. */
export function stepTime(time: number, frames: number, fps: number, duration: number): number {
  return timeOfFrame(frameAt(time, fps) + Math.trunc(frames), fps, duration);
}

/**
 * Frame rate from consecutive presented frames: `samples` are
 * [mediaTime, presentedFrames] pairs in arrival order. Only gaps of exactly
 * one presented frame count, so missed callbacks and seeks are skipped, and
 * the median keeps an occasional dropped frame from moving the result.
 * Returns null until there is enough evidence.
 */
export function estimateFrameRate(samples: readonly [number, number][]): number | null {
  const intervals: number[] = [];
  for (let index = 1; index < samples.length; index += 1) {
    const [time, presented] = samples[index];
    const [previousTime, previousPresented] = samples[index - 1];
    const interval = time - previousTime;
    if (presented - previousPresented === 1 && interval > 0 && interval < 0.5) {
      intervals.push(interval);
    }
  }
  if (intervals.length < 8) return null;
  intervals.sort((a, b) => a - b);
  const median = intervals[Math.floor(intervals.length / 2)];
  const measured = 1 / median;
  const nearest = STANDARD_FRAME_RATES.reduce((best, rate) =>
    Math.abs(rate - measured) < Math.abs(best - measured) ? rate : best,
  );
  return Math.abs(nearest - measured) / nearest < 0.02 ? nearest : Math.round(measured * 100) / 100;
}

export function sortEvents(events: readonly VideoPaneEvent[]): VideoPaneEvent[] {
  return events
    .filter((event) => event && typeof event.id === "string" && finite(event.time))
    .sort((a, b) => a.time - b.time || a.id.localeCompare(b.id));
}

/** The first event strictly after (direction 1) or before (-1) `time`. */
export function adjacentEvent(
  sorted: readonly VideoPaneEvent[],
  time: number,
  direction: 1 | -1,
  tolerance: number,
): VideoPaneEvent | null {
  if (direction === 1) {
    return sorted.find((event) => event.time > time + tolerance) ?? null;
  }
  for (let index = sorted.length - 1; index >= 0; index -= 1) {
    if (sorted[index].time < time - tolerance) return sorted[index];
  }
  return null;
}

export function indexOverlays(overlays: readonly VideoPaneOverlay[]): IndexedOverlays {
  const sorted = overlays
    .filter((overlay) => overlay && finite(overlay.time) && Array.isArray(overlay.shapes))
    .sort((a, b) => a.time - b.time);
  let maxSpan = 0;
  for (const overlay of sorted) {
    if (finite(overlay.end) && overlay.end > overlay.time) {
      maxSpan = Math.max(maxSpan, overlay.end - overlay.time);
    }
  }
  return { sorted, maxSpan };
}

/**
 * Overlays on the frame shown at `time`. A point-in-time overlay belongs to
 * the frame its time falls in; one with an end covers every frame from its
 * time's through its end's. Deciding by frame index, not by distance in
 * seconds, keeps a per-frame detection on exactly one frame.
 */
export function overlaysAt(
  index: IndexedOverlays,
  time: number,
  fps: number,
): VideoPaneOverlay[] {
  const { sorted, maxSpan } = index;
  const frame = frameAt(time, fps);
  // Anything starting after the next frame begins cannot cover this one.
  const latestStart = (frame + 1) / fps;
  let low = 0;
  let high = sorted.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (sorted[middle].time < latestStart) low = middle + 1;
    else high = middle;
  }
  const earliestStart = frame / fps - maxSpan - 1 / fps;
  const visible: VideoPaneOverlay[] = [];
  for (let position = low - 1; position >= 0; position -= 1) {
    const overlay = sorted[position];
    if (overlay.time < earliestStart) break;
    const end = finite(overlay.end) && overlay.end > overlay.time ? overlay.end : overlay.time;
    if (frameAt(overlay.time, fps) <= frame && frame <= frameAt(end, fps)) {
      visible.push(overlay);
    }
  }
  return visible.reverse();
}

/** The rectangle a contained video occupies inside its box, in box pixels. */
export function containedRect(
  boxWidth: number,
  boxHeight: number,
  videoWidth: number,
  videoHeight: number,
): { left: number; top: number; width: number; height: number } {
  if (!(boxWidth > 0 && boxHeight > 0 && videoWidth > 0 && videoHeight > 0)) {
    return { left: 0, top: 0, width: Math.max(boxWidth, 0), height: Math.max(boxHeight, 0) };
  }
  const scale = Math.min(boxWidth / videoWidth, boxHeight / videoHeight);
  const width = videoWidth * scale;
  const height = videoHeight * scale;
  return { left: (boxWidth - width) / 2, top: (boxHeight - height) / 2, width, height };
}

/** 1:02:03.45 or 2:03.45: hundredths, because reviewers place frames. */
export function formatVideoClock(time: number): string {
  const total = finite(time) && time > 0 ? time : 0;
  const hundredths = Math.floor(total * 100 + 1e-6);
  const hours = Math.floor(hundredths / 360_000);
  const minutes = Math.floor((hundredths % 360_000) / 6_000);
  const seconds = Math.floor((hundredths % 6_000) / 100);
  const fraction = hundredths % 100;
  const pad = (value: number) => String(value).padStart(2, "0");
  const clock = `${pad(seconds)}.${pad(fraction)}`;
  return hours > 0 ? `${hours}:${pad(minutes)}:${clock}` : `${minutes}:${clock}`;
}

/** Where a shape's label sits: its first point, in 0..1 frame coordinates. */
export function shapeAnchor(shape: VideoPaneShape): [number, number] | null {
  const point =
    shape.kind === "line"
      ? [shape.x1, shape.y1]
      : shape.kind === "polygon"
        ? shape.points?.[0]
        : [shape.x, shape.y];
  return point && finite(point[0]) && finite(point[1]) ? [point[0], point[1]] : null;
}
