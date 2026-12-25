/**
 * A brokerage-style line of one series: gradient under a smooth line, a
 * dashed reference at the first reading, the latest reading marked, and a
 * crosshair readout under the pointer. Responsive by stretching the SVG box
 * and keeping strokes unscaled; the dot, crosshair and readout are HTML
 * placed in percentages so they never distort with the box.
 */
import { useId, useState } from "react";
import type { PointerEvent } from "react";

import {
  monotoneAreaPath,
  monotoneLinePath,
  nearestTrendIndex,
  scaleTrend,
  type TrendPoint,
} from "./trendChartGeometry";

const WIDTH = 320;
const HEIGHT = 64;
const PAD_Y = 6;

export type TrendTone = "up" | "down" | "flat";

const TONE_CLASS: Record<TrendTone, string> = {
  up: "text-emerald-600 dark:text-emerald-400",
  down: "text-red-600 dark:text-red-400",
  flat: "text-muted-foreground",
};

export interface TrendChartProps {
  points: readonly TrendPoint[];
  /** Which way the change reads: the caller decides whether up is good. */
  tone: TrendTone;
  formatValue: (value: number) => string;
  formatStamp: (t: number) => string;
  ariaLabel: string;
  /** Pixel height of the chart; the box scales to it. */
  heightClass?: string;
}

export function TrendChart({
  points,
  tone,
  formatValue,
  formatStamp,
  ariaLabel,
  heightClass = "h-16",
}: TrendChartProps) {
  const gradientId = useId();
  const [hover, setHover] = useState<number | null>(null);
  const scaled = scaleTrend(points, {
    width: WIDTH,
    height: HEIGHT,
    padY: PAD_Y,
  });
  if (!scaled) return null;
  const { xs, ys, baselineY } = scaled;
  const line = monotoneLinePath(xs, ys);
  const area = monotoneAreaPath(xs, ys, HEIGHT);
  const last = xs.length - 1;
  const active = hover ?? last;
  const activePoint = points[active]!;
  const pct = (value: number, of: number) => `${(value / of) * 100}%`;
  // The readout hangs from the crosshair but never off the chart: near an
  // edge it grows inward instead of being clipped by the card.
  const activeShare = xs[active]! / WIDTH;
  const readoutClass =
    activeShare < 0.2
      ? "translate-x-0"
      : activeShare > 0.8
        ? "-translate-x-full"
        : "-translate-x-1/2";

  const onMove = (event: PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width === 0) return;
    const x = ((event.clientX - rect.left) / rect.width) * WIDTH;
    setHover(nearestTrendIndex(xs, x));
  };

  return (
    <div
      className={`relative w-full select-none ${heightClass} ${TONE_CLASS[tone]}`}
      role="img"
      aria-label={ariaLabel}
      onPointerMove={onMove}
      onPointerLeave={() => setHover(null)}
      data-testid="trend-chart"
    >
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        preserveAspectRatio="none"
        className="absolute inset-0 h-full w-full overflow-visible"
        aria-hidden
      >
        <defs>
          <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="currentColor" stopOpacity="0.28" />
            <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={area} fill={`url(#${gradientId})`} stroke="none" />
        <line
          x1="0"
          x2={WIDTH}
          y1={baselineY}
          y2={baselineY}
          stroke="currentColor"
          strokeOpacity="0.35"
          strokeWidth="1"
          strokeDasharray="3 4"
          vectorEffect="non-scaling-stroke"
        />
        <path
          d={line}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      {hover !== null ? (
        <div
          className="pointer-events-none absolute inset-y-0 w-px bg-current opacity-40"
          style={{ left: pct(xs[active]!, WIDTH) }}
          aria-hidden
        />
      ) : null}
      <div
        className="pointer-events-none absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-current shadow-[0_0_0_3px_rgba(255,255,255,0.9)] dark:shadow-[0_0_0_3px_rgba(0,0,0,0.6)]"
        style={{ left: pct(xs[active]!, WIDTH), top: pct(ys[active]!, HEIGHT) }}
        aria-hidden
      />
      {hover !== null ? (
        <div
          className={`pointer-events-none absolute -top-5 ${readoutClass} whitespace-nowrap rounded border border-border bg-popover px-1.5 py-0.5 font-mono text-caption text-popover-foreground shadow-sm`}
          style={{ left: pct(xs[active]!, WIDTH) }}
          data-testid="trend-chart-readout"
        >
          <span className="font-medium">{formatValue(activePoint.v)}</span>
          <span className="ml-1 text-muted-foreground">
            {formatStamp(activePoint.t)}
          </span>
        </div>
      ) : null}
    </div>
  );
}
