/**
 * Geometry for a small line chart of one series over time.
 *
 * Pure: takes points, returns SVG path strings and scaled coordinates. The
 * component draws; this decides where. The curve is monotone cubic (the
 * Fritsch-Carlson tangents d3's ``curveMonotoneX`` uses), so a smoothed line
 * never overshoots a reading -- a chart of a score must not draw a peak the
 * data never reached, however nice a spline looks.
 */

export interface TrendPoint {
  /** Epoch milliseconds. */
  t: number;
  v: number;
}

export interface TrendBox {
  width: number;
  height: number;
  /** Vertical padding so the line's stroke and the end dot stay inside. */
  padY: number;
}

export interface ScaledTrend {
  xs: number[];
  ys: number[];
  low: number;
  high: number;
  /** y of the first value: the dashed reference a Robinhood chart hangs from. */
  baselineY: number;
}

/** Map readings onto the box: x by time order (evenly when the stamps are
 *  unusable), y by value with the padding kept clear. A flat series sits on
 *  the middle line rather than dividing by zero. */
export function scaleTrend(
  points: readonly TrendPoint[],
  box: TrendBox,
): ScaledTrend | null {
  if (points.length < 2) return null;
  const values = points.map((point) => point.v);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low;
  const innerHeight = Math.max(1, box.height - box.padY * 2);
  const stamps = points.map((point) => point.t);
  const t0 = stamps[0]!;
  const t1 = stamps[stamps.length - 1]!;
  const byTime = Number.isFinite(t0) && Number.isFinite(t1) && t1 > t0;
  const xs = points.map((point, index) => {
    const ratio = byTime
      ? Math.min(1, Math.max(0, (point.t - t0) / (t1 - t0)))
      : index / (points.length - 1);
    return ratio * box.width;
  });
  const yOf = (value: number) =>
    span === 0
      ? box.height / 2
      : box.padY + (1 - (value - low) / span) * innerHeight;
  return {
    xs,
    ys: values.map(yOf),
    low,
    high,
    baselineY: yOf(values[0]!),
  };
}

/** Fritsch-Carlson tangents: monotone between neighbours, zero at a turn. */
function monotoneTangents(
  xs: readonly number[],
  ys: readonly number[],
): number[] {
  const n = xs.length;
  const slopes: number[] = [];
  for (let i = 0; i < n - 1; i += 1) {
    const dx = xs[i + 1]! - xs[i]!;
    slopes.push(dx === 0 ? 0 : (ys[i + 1]! - ys[i]!) / dx);
  }
  const tangents: number[] = new Array<number>(n).fill(0);
  tangents[0] = slopes[0]!;
  tangents[n - 1] = slopes[n - 2]!;
  for (let i = 1; i < n - 1; i += 1) {
    const a = slopes[i - 1]!;
    const b = slopes[i]!;
    if (a === 0 || b === 0 || Math.sign(a) !== Math.sign(b)) {
      tangents[i] = 0;
    } else {
      // Harmonic mean weighted by the interval widths.
      const dx0 = xs[i]! - xs[i - 1]!;
      const dx1 = xs[i + 1]! - xs[i]!;
      const common = dx0 + dx1;
      tangents[i] = (3 * common) / ((common + dx1) / a + (common + dx0) / b);
    }
  }
  return tangents;
}

const fmt = (value: number) => (Math.round(value * 100) / 100).toString();

/** The line as cubic Bezier segments through every reading. */
export function monotoneLinePath(
  xs: readonly number[],
  ys: readonly number[],
): string {
  if (xs.length === 0) return "";
  if (xs.length === 1) return `M${fmt(xs[0]!)},${fmt(ys[0]!)}`;
  const tangents = monotoneTangents(xs, ys);
  let path = `M${fmt(xs[0]!)},${fmt(ys[0]!)}`;
  for (let i = 0; i < xs.length - 1; i += 1) {
    const dx = (xs[i + 1]! - xs[i]!) / 3;
    const c1x = xs[i]! + dx;
    const c1y = ys[i]! + dx * tangents[i]!;
    const c2x = xs[i + 1]! - dx;
    const c2y = ys[i + 1]! - dx * tangents[i + 1]!;
    path += ` C${fmt(c1x)},${fmt(c1y)} ${fmt(c2x)},${fmt(c2y)} ${fmt(xs[i + 1]!)},${fmt(ys[i + 1]!)}`;
  }
  return path;
}

/** The line closed down to the bottom edge, for the gradient fill. */
export function monotoneAreaPath(
  xs: readonly number[],
  ys: readonly number[],
  bottom: number,
): string {
  const line = monotoneLinePath(xs, ys);
  if (!line || xs.length < 2) return "";
  return `${line} L${fmt(xs[xs.length - 1]!)},${fmt(bottom)} L${fmt(xs[0]!)},${fmt(bottom)} Z`;
}

/** The reading nearest to a pointer x, for the hover readout. */
export function nearestTrendIndex(xs: readonly number[], x: number): number {
  let best = 0;
  let bestDistance = Infinity;
  for (let i = 0; i < xs.length; i += 1) {
    const distance = Math.abs(xs[i]! - x);
    if (distance < bestDistance) {
      best = i;
      bestDistance = distance;
    }
  }
  return best;
}

/** Signed change of the series: last minus first, and as a share of the first. */
export function trendChange(points: readonly TrendPoint[]): {
  delta: number;
  pct: number | null;
} | null {
  if (points.length < 2) return null;
  const first = points[0]!.v;
  const last = points[points.length - 1]!.v;
  const delta = last - first;
  return { delta, pct: first === 0 ? null : (delta / Math.abs(first)) * 100 };
}
