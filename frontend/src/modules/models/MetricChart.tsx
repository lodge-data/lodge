import { useEffect, useMemo, useRef, useState } from "react";

import { useI18n } from "@/lib/i18n";
import {
  axisTicks,
  formatMetricValue,
  type ChartLine,
} from "./trackingPresentation";

const HEIGHT = 150;
const MARGIN = { top: 8, right: 10, bottom: 20, left: 44 };

interface Props {
  name: string;
  lines: ChartLine[];
}

/** One metric over steps, one line per run, with a crosshair that reads every run at a step. */
export function MetricChart({ name, lines }: Props) {
  const { t: i18nT } = useI18n();
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(320);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const node = frame.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) =>
      setWidth(Math.max(160, Math.floor(entry.contentRect.width))),
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const geometry = useMemo(() => {
    const values = lines.flatMap((line) => line.points.map((point) => point.value));
    const steps = lines.flatMap((line) => line.points.map((point) => point.step));
    const minStep = Math.min(...steps);
    const maxStep = Math.max(...steps);
    let minValue = Math.min(...values);
    let maxValue = Math.max(...values);
    if (minValue === maxValue) {
      minValue -= 0.5;
      maxValue += 0.5;
    }
    const innerWidth = width - MARGIN.left - MARGIN.right;
    const innerHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
    const x = (step: number) =>
      MARGIN.left + (maxStep === minStep ? innerWidth / 2 : ((step - minStep) / (maxStep - minStep)) * innerWidth);
    const y = (value: number) =>
      MARGIN.top + innerHeight - ((value - minValue) / (maxValue - minValue)) * innerHeight;
    return {
      minStep,
      maxStep,
      x,
      y,
      yTicks: axisTicks(minValue, maxValue),
      xTicks: axisTicks(minStep, maxStep, 4).filter(Number.isInteger),
      stepList: [...new Set(steps)].sort((a, b) => a - b),
    };
  }, [lines, width]);

  function onMove(event: React.MouseEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const px = event.clientX - box.left;
    let nearest = geometry.stepList[0];
    let best = Infinity;
    for (const step of geometry.stepList) {
      const distance = Math.abs(geometry.x(step) - px);
      if (distance < best) {
        best = distance;
        nearest = step;
      }
    }
    setHover(nearest);
  }

  const readings =
    hover === null
      ? []
      : lines.flatMap((line) => {
          const point = line.points.find((item) => item.step === hover);
          return point ? [{ line, value: point.value }] : [];
        });

  return (
    <figure className="min-w-0 border p-2" data-testid={`metric-chart-${name}`}>
      <figcaption className="mb-1 truncate text-xs font-medium" title={name}>
        {name}
      </figcaption>
      <div ref={frame} className="relative">
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          aria-label={i18nT("{value0} over steps", { value0: name })}
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
        >
          {geometry.yTicks.map((tick) => (
            <g key={`y${tick}`}>
              <line
                x1={MARGIN.left}
                x2={width - MARGIN.right}
                y1={geometry.y(tick)}
                y2={geometry.y(tick)}
                className="stroke-border"
                strokeWidth={1}
              />
              <text
                x={MARGIN.left - 4}
                y={geometry.y(tick)}
                textAnchor="end"
                dominantBaseline="middle"
                className="fill-muted-foreground text-caption"
              >
                {formatMetricValue(tick)}
              </text>
            </g>
          ))}
          {geometry.xTicks.map((tick) => (
            <text
              key={`x${tick}`}
              x={geometry.x(tick)}
              y={HEIGHT - 6}
              textAnchor="middle"
              className="fill-muted-foreground text-caption"
            >
              {tick}
            </text>
          ))}
          {lines.map((line) => (
            <g key={line.runId}>
              <polyline
                fill="none"
                stroke={line.color}
                strokeWidth={2}
                strokeLinejoin="round"
                points={line.points
                  .map((point) => `${geometry.x(point.step)},${geometry.y(point.value)}`)
                  .join(" ")}
              />
              {line.points.length === 1 ? (
                <circle
                  cx={geometry.x(line.points[0].step)}
                  cy={geometry.y(line.points[0].value)}
                  r={4}
                  fill={line.color}
                />
              ) : null}
            </g>
          ))}
          {hover !== null ? (
            <g pointerEvents="none">
              <line
                x1={geometry.x(hover)}
                x2={geometry.x(hover)}
                y1={MARGIN.top}
                y2={HEIGHT - MARGIN.bottom}
                className="stroke-muted-foreground"
                strokeDasharray="3 3"
              />
              {readings.map(({ line, value }) => (
                <circle
                  key={line.runId}
                  cx={geometry.x(hover)}
                  cy={geometry.y(value)}
                  r={4}
                  fill={line.color}
                  className="stroke-background"
                  strokeWidth={2}
                />
              ))}
            </g>
          ) : null}
        </svg>
        {hover !== null ? (
          <div
            className="pointer-events-none absolute top-1 z-10 rounded border bg-popover px-2 py-1 text-caption shadow-sm"
            style={{
              left: Math.min(Math.max(geometry.x(hover) + 8, 0), width - 150),
            }}
            data-testid="metric-chart-tooltip"
          >
            <div className="text-muted-foreground">
              {i18nT("Step {value0}", { value0: hover })}
            </div>
            {readings.map(({ line, value }) => (
              <div key={line.runId} className="flex items-center gap-1.5">
                <span
                  className="inline-block h-2 w-2 shrink-0"
                  style={{ background: line.color }}
                />
                <span className="truncate">{line.label}</span>
                <span className="ml-auto pl-2 font-mono">{formatMetricValue(value)}</span>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </figure>
  );
}
