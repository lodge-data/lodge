/**
 * The arithmetic behind a zoomable, clickable timeline.
 *
 * All of it is pure. Zoom, pan, hit-testing and marker clustering are decisions
 * about numbers, not about the DOM, so they are decided here and merely drawn
 * elsewhere. That is also the only way to test them: this repo has no jsdom, so
 * anything entangled with an element is untestable by construction.
 */

/** A half-open interval of wall-clock time, in epoch seconds. */
export interface TimeWindow {
  startEpochSeconds: number;
  endEpochSeconds: number;
}

/**
 * Finest window the control will zoom to. A second is the finest instant the
 * rest of the timeline stack speaks in, so zooming past it would magnify
 * rounding rather than data.
 */
export const MIN_WINDOW_SECONDS = 1;

/** How much one zoom step changes the visible span. */
export const ZOOM_STEP = 1.6;

export function windowSpan(window: TimeWindow): number {
  return Math.max(window.endEpochSeconds - window.startEpochSeconds, 0);
}

/**
 * Where an instant sits inside a window, as 0..1.
 *
 * Not clamped: callers draw off-window annotations by testing the ratio, and a
 * clamp here would pile everything earlier than the view onto the left edge.
 */
export function ratioOf(epochSeconds: number, window: TimeWindow): number {
  const span = windowSpan(window);
  if (span <= 0) return 0;
  return (epochSeconds - window.startEpochSeconds) / span;
}

export function epochAtRatio(ratio: number, window: TimeWindow): number {
  return Math.round(window.startEpochSeconds + ratio * windowSpan(window));
}

/**
 * Keep a window inside the data's own bounds without changing how wide it is.
 *
 * Panning past the end should stop, not stretch. Shrinking the width on contact
 * with the edge is the behaviour that makes a dragged timeline feel like it is
 * slipping, so the width survives and only the position moves.
 */
export function clampWindow(
  window: TimeWindow,
  bounds: TimeWindow,
): TimeWindow {
  const boundsSpan = windowSpan(bounds);
  if (boundsSpan <= 0) return { ...bounds };
  const span = Math.min(
    Math.max(windowSpan(window), MIN_WINDOW_SECONDS),
    boundsSpan,
  );
  let start = window.startEpochSeconds;
  if (start < bounds.startEpochSeconds) start = bounds.startEpochSeconds;
  if (start + span > bounds.endEpochSeconds) {
    start = bounds.endEpochSeconds - span;
  }
  return {
    startEpochSeconds: Math.round(start),
    endEpochSeconds: Math.round(start + span),
  };
}

/**
 * Zoom about a point, so the instant under the cursor stays under the cursor.
 *
 * ``factor`` above one zooms in. Anchoring on the focus is what separates a
 * timeline from a pair of range inputs: a person zooms into the part they are
 * pointing at, and re-centring on the middle throws that part off screen.
 */
export function zoomWindow(
  window: TimeWindow,
  bounds: TimeWindow,
  factor: number,
  focusRatio: number,
): TimeWindow {
  const boundsSpan = windowSpan(bounds);
  if (boundsSpan <= 0 || factor <= 0) return clampWindow(window, bounds);
  const focus = epochAtRatio(clamp01(focusRatio), window);
  const span = Math.min(
    Math.max(windowSpan(window) / factor, MIN_WINDOW_SECONDS),
    boundsSpan,
  );
  return clampWindow(
    {
      startEpochSeconds: focus - span * clamp01(focusRatio),
      endEpochSeconds: focus + span * (1 - clamp01(focusRatio)),
    },
    bounds,
  );
}

/** Slide the window by a fraction of its own width. */
export function panWindow(
  window: TimeWindow,
  bounds: TimeWindow,
  deltaRatio: number,
): TimeWindow {
  const shift = windowSpan(window) * deltaRatio;
  return clampWindow(
    {
      startEpochSeconds: window.startEpochSeconds + shift,
      endEpochSeconds: window.endEpochSeconds + shift,
    },
    bounds,
  );
}

/**
 * Zoom factor for one wheel or pinch event, proportional to how far it moved.
 *
 * A fixed step per event made a trackpad pinch (dozens of tiny events) leap
 * and a mouse notch crawl. Scaling by the delta gives both the continuous feel
 * of an editing timeline.
 */
export function wheelZoomFactor(deltaY: number, deltaMode = 0): number {
  const pixels =
    deltaMode === 1 ? deltaY * 16 : deltaMode === 2 ? deltaY * 400 : deltaY;
  const clamped = Math.max(-200, Math.min(200, pixels));
  return Math.exp(-clamped * 0.0025);
}

/** Move one edge of the window to an instant, keeping the other edge still. */
export function resizeWindowEdge(
  window: TimeWindow,
  bounds: TimeWindow,
  edge: "start" | "end",
  epochSeconds: number,
): TimeWindow {
  const start =
    edge === "start"
      ? Math.min(
          Math.max(epochSeconds, bounds.startEpochSeconds),
          window.endEpochSeconds - MIN_WINDOW_SECONDS,
        )
      : window.startEpochSeconds;
  const end =
    edge === "end"
      ? Math.max(
          Math.min(epochSeconds, bounds.endEpochSeconds),
          window.startEpochSeconds + MIN_WINDOW_SECONDS,
        )
      : window.endEpochSeconds;
  return clampWindow(
    { startEpochSeconds: start, endEpochSeconds: end },
    bounds,
  );
}

/** Slide the window, keeping its width, so an instant sits in its middle. */
export function centerWindowAt(
  window: TimeWindow,
  bounds: TimeWindow,
  epochSeconds: number,
): TimeWindow {
  const half = windowSpan(window) / 2;
  return clampWindow(
    {
      startEpochSeconds: epochSeconds - half,
      endEpochSeconds: epochSeconds + half,
    },
    bounds,
  );
}

/**
 * The window a brush across the track selects.
 *
 * A brush narrower than one pixel of intent is a mis-click, not a selection, so
 * anything under the minimum span is refused and the caller keeps the view it
 * had rather than slamming to a one-second window.
 */
export function brushWindow(
  fromRatio: number,
  toRatio: number,
  window: TimeWindow,
  bounds: TimeWindow,
): TimeWindow | null {
  const low = Math.min(clamp01(fromRatio), clamp01(toRatio));
  const high = Math.max(clamp01(fromRatio), clamp01(toRatio));
  const start = epochAtRatio(low, window);
  const end = epochAtRatio(high, window);
  if (end - start < MIN_WINDOW_SECONDS) return null;
  return clampWindow(
    { startEpochSeconds: start, endEpochSeconds: end },
    bounds,
  );
}

/** One thing on the timeline: a marker when `kind` is event, a bar when span. */
export interface TimelineAnnotation {
  id: string;
  kind: "event" | "span";
  label: string;
  relationship_type: string;
  relationship_label: string;
  direction: string;
  target_entity_id: string | null;
  target_entity_type: string | null;
  start: string;
  end: string | null;
  open_start: boolean;
  open_end: boolean;
}

/** An annotation with its ISO stamps already resolved to epoch seconds. */
export interface PlacedAnnotation {
  annotation: TimelineAnnotation;
  startEpochSeconds: number;
  /** Null only for a span the data never closed. */
  endEpochSeconds: number | null;
}

/**
 * The interval an annotation occupies for drawing and hit-testing.
 *
 * An open end has no instant to draw to, so the caller supplies the edge of the
 * known world -- normally the timeline's own end -- rather than this module
 * inventing "now" and making the same annotation move between renders.
 */
export function occupiedInterval(
  placed: PlacedAnnotation,
  openEndEpochSeconds: number,
): TimeWindow {
  const start = placed.annotation.open_start
    ? Math.min(placed.startEpochSeconds, openEndEpochSeconds)
    : placed.startEpochSeconds;
  const end =
    placed.endEpochSeconds ??
    Math.max(openEndEpochSeconds, placed.startEpochSeconds);
  return {
    startEpochSeconds: Math.min(start, end),
    endEpochSeconds: Math.max(start, end),
  };
}

/** Whether any part of an annotation falls inside the visible window. */
export function overlapsWindow(
  placed: PlacedAnnotation,
  window: TimeWindow,
  openEndEpochSeconds: number,
): boolean {
  const interval = occupiedInterval(placed, openEndEpochSeconds);
  return (
    interval.endEpochSeconds >= window.startEpochSeconds &&
    interval.startEpochSeconds <= window.endEpochSeconds
  );
}

/**
 * Whether an annotation held at one instant.
 *
 * This is the same rule the relationship SQL applies for `valid_at`: inside the
 * stated bounds, with an unstated side meaning unbounded. Answering it here
 * rather than over the network is what lets the playhead move without a request
 * per frame.
 */
export function isActiveAt(
  placed: PlacedAnnotation,
  epochSeconds: number,
): boolean {
  const startsInTime =
    placed.annotation.open_start || placed.startEpochSeconds <= epochSeconds;
  const endsInTime =
    placed.endEpochSeconds === null || placed.endEpochSeconds >= epochSeconds;
  return startsInTime && endsInTime;
}

/**
 * A cluster of markers that would otherwise land on the same few pixels.
 *
 * A season of games at year zoom is a hundred marks inside twenty pixels: drawn
 * individually they are an unclickable smudge, and each one still costs a DOM
 * node. Grouped, the lane shows how many happened around there and expands when
 * the person zooms in.
 */
export interface MarkerCluster {
  key: string;
  epochSeconds: number;
  items: PlacedAnnotation[];
}

/**
 * Group markers that fall closer together than ``minGapPx`` on screen.
 *
 * Input must be sorted by start; the server sorts each lane, and re-sorting a
 * five-hundred item lane on every pan would be the most expensive thing this
 * component does.
 */
export function clusterMarkers(
  placed: PlacedAnnotation[],
  window: TimeWindow,
  widthPx: number,
  minGapPx: number,
): MarkerCluster[] {
  const clusters: MarkerCluster[] = [];
  if (widthPx <= 0) return clusters;
  const span = windowSpan(window);
  if (span <= 0) return clusters;
  const minGapSeconds = (minGapPx / widthPx) * span;
  for (const item of placed) {
    const last = clusters[clusters.length - 1];
    if (
      last &&
      item.startEpochSeconds - last.items[0].startEpochSeconds < minGapSeconds
    ) {
      last.items.push(item);
      continue;
    }
    clusters.push({
      key: item.annotation.id,
      epochSeconds: item.startEpochSeconds,
      items: [item],
    });
  }
  // Anchor each cluster on a real observation nearest its centre. A mean
  // timestamp can fall between games, so clicking it selects no appearance.
  for (const cluster of clusters) {
    const centre =
      cluster.items.reduce((sum, item) => sum + item.startEpochSeconds, 0) /
      cluster.items.length;
    cluster.epochSeconds = cluster.items.reduce((nearest, item) =>
      Math.abs(item.startEpochSeconds - centre) <
      Math.abs(nearest.startEpochSeconds - centre)
        ? item
        : nearest,
    ).startEpochSeconds;
  }
  return clusters;
}

/**
 * The annotation nearest an instant, within a tolerance.
 *
 * Clicking near a marker should select the marker; clicking in empty track
 * should move the playhead where it was clicked. Returning null for "nothing is
 * close" is what keeps those two gestures distinct.
 */
export function nearestAnnotation(
  placed: PlacedAnnotation[],
  epochSeconds: number,
  toleranceSeconds: number,
): PlacedAnnotation | null {
  let best: PlacedAnnotation | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const item of placed) {
    const distance = Math.abs(item.startEpochSeconds - epochSeconds);
    if (distance < bestDistance) {
      best = item;
      bestDistance = distance;
    }
  }
  return best !== null && bestDistance <= toleranceSeconds ? best : null;
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(Math.max(value, 0), 1);
}

/** A span placed on a stacked track so overlapping intervals stay readable. */
export interface PackedSpan {
  span: PlacedAnnotation;
  /** 0-based row within the lane. */
  track: number;
}

/**
 * Minimum pixels between bars on one track.
 *
 * Two stints that merely touch still need separating, because a bar carries its
 * label inside it: packing purely on time overlap butts them together and the
 * labels read as one word -- "Summit KidsUnited States Military Academy".
 */
const TRACK_GAP_PX = 6;

/**
 * Assign overlapping spans to stacked tracks.
 *
 * Drawing every span of a lane in one row means a person with six concurrent
 * affiliations gets six bars on top of each other: the shorter vanish under the
 * longer and the labels collide into nonsense. Greedy first-fit by start time is
 * the standard interval-packing answer and is stable -- a span keeps its track
 * as long as the spans before it do, so bars do not jump rows while zooming.
 *
 * Packing is measured in PIXELS, not seconds, because whether two bars collide
 * depends on the current zoom: stints a month apart overlap on a decade-wide
 * axis and are plainly separate on a month-wide one.
 */
export function packSpans(
  spans: PlacedAnnotation[],
  window: TimeWindow,
  widthPx: number,
  openEndEpochSeconds: number,
): PackedSpan[] {
  const ordered = [...spans].sort((a, b) => {
    const byStart = a.startEpochSeconds - b.startEpochSeconds;
    if (byStart !== 0) return byStart;
    // Longest first at equal starts, so the dominant fact takes the top track.
    const aEnd = occupiedInterval(a, openEndEpochSeconds).endEpochSeconds;
    const bEnd = occupiedInterval(b, openEndEpochSeconds).endEpochSeconds;
    return bEnd - aEnd;
  });
  const trackEnds: number[] = [];
  const packed: PackedSpan[] = [];
  for (const span of ordered) {
    const interval = occupiedInterval(span, openEndEpochSeconds);
    const leftPx = ratioOf(interval.startEpochSeconds, window) * widthPx;
    const rightPx = ratioOf(interval.endEpochSeconds, window) * widthPx;
    let track = trackEnds.findIndex((end) => end + TRACK_GAP_PX <= leftPx);
    if (track === -1) {
      track = trackEnds.length;
      trackEnds.push(rightPx);
    } else {
      trackEnds[track] = Math.max(trackEnds[track], rightPx);
    }
    packed.push({ span, track });
  }
  return packed;
}

/** How many tracks a packing needs. */
export function trackCount(packed: PackedSpan[]): number {
  return packed.reduce((most, item) => Math.max(most, item.track + 1), 0);
}

/**
 * A stable colour index for a span, so an affiliation keeps its colour.
 *
 * Keyed on the target entity rather than position: a bar that changed colour
 * when another span was filtered out would read as a different thing.
 */
export function colorIndexFor(
  annotation: TimelineAnnotation,
  buckets: number,
): number {
  const key = annotation.target_entity_id ?? annotation.label;
  let hash = 0;
  for (let index = 0; index < key.length; index += 1) {
    hash = (hash * 31 + key.charCodeAt(index)) | 0;
  }
  return Math.abs(hash) % Math.max(buckets, 1);
}

/**
 * Pixels an annotation needs before a bar says more than a tick would.
 *
 * A bar carries a label and a duration; below this it carries neither legibly,
 * and a lane of them is a smear that hides the very density it is trying to
 * show.
 */
export const MIN_BAR_PX = 24;

/**
 * Should this lane draw occurrences rather than bars?
 *
 * A player's 172 game appearances are discrete occurrences, but they arrive as
 * open-ended intervals -- valid_from is the game date and valid_to was never
 * written -- so each one draws as a bar running to the right edge and 172 of
 * them overlap into an unreadable band. The honest reading is density, not
 * kind: when annotations are packed tighter than a bar can be read, they are
 * occurrences and belong as ticks.
 */
export function laneIsDense(count: number, widthPx: number): boolean {
  if (count <= 1 || widthPx <= 0) return false;
  return widthPx / count < MIN_BAR_PX;
}
