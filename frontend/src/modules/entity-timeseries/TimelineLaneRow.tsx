import { useMemo } from "react";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";

import type { PlacedLane } from "./entityTimelineApi";
import { TIMELINE_GRID } from "./timelineLayout";
import { formatAtUnit, type TimeUnit } from "./timelineScale";
import {
  clusterMarkers,
  colorIndexFor,
  laneIsDense,
  occupiedInterval,
  overlapsWindow,
  packSpans,
  ratioOf,
  trackCount,
  type PlacedAnnotation,
  type TimeWindow,
} from "./timelineViewport";

/** Closest two markers may sit before they are drawn as one. */
const MIN_MARKER_GAP_PX = 9;

/** Height of one packed track, and the gap between tracks. */
const TRACK_HEIGHT_PX = 20;
const TRACK_ROW_GAP_PX = 4;

/**
 * Bar colours, keyed by target so an affiliation keeps its colour.
 *
 * One flat fill for every bar made a lane of concurrent stints read as a single
 * grey smear; distinct hues let the eye follow one organisation across the
 * axis. Each entry pairs a resting and an active treatment so selection stays
 * legible without changing hue -- the colour identifies the thing, the
 * brightness says whether it is live at the playhead.
 */
const SPAN_COLORS = [
  {
    rest: "border-sky-500/50 bg-sky-500/15 text-sky-900 dark:bg-sky-500/20 dark:text-sky-50",
    active: "border-sky-600 bg-sky-500 text-white dark:border-sky-400",
    tick: "bg-sky-400",
  },
  {
    rest: "border-emerald-500/50 bg-emerald-500/15 text-emerald-900 dark:bg-emerald-500/20 dark:text-emerald-50",
    active:
      "border-emerald-600 bg-emerald-500 text-white dark:border-emerald-400",
    tick: "bg-emerald-400",
  },
  {
    rest: "border-violet-500/50 bg-violet-500/15 text-violet-900 dark:bg-violet-500/20 dark:text-violet-50",
    active: "border-violet-600 bg-violet-500 text-white dark:border-violet-400",
    tick: "bg-violet-400",
  },
  {
    rest: "border-amber-500/50 bg-amber-500/15 text-amber-900 dark:bg-amber-500/20 dark:text-amber-50",
    active: "border-amber-600 bg-amber-500 text-white dark:border-amber-400",
    tick: "bg-amber-400",
  },
  {
    rest: "border-rose-500/50 bg-rose-500/15 text-rose-900 dark:bg-rose-500/20 dark:text-rose-50",
    active: "border-rose-600 bg-rose-500 text-white dark:border-rose-400",
    tick: "bg-rose-400",
  },
  {
    rest: "border-cyan-500/50 bg-cyan-500/15 text-cyan-900 dark:bg-cyan-500/20 dark:text-cyan-50",
    active: "border-cyan-600 bg-cyan-500 text-white dark:border-cyan-400",
    tick: "bg-cyan-400",
  },
];

/** Below this a bar cannot hold readable text; the tooltip carries it. */
const MIN_LABEL_WIDTH_PX = 56;

export interface TimelineLaneRowProps {
  lane: PlacedLane;
  window: TimeWindow;
  /** Instant an unclosed span is drawn out to. */
  openEndEpochSeconds: number;
  widthPx: number;
  unit: TimeUnit;
  selectedEpochSeconds: number;
  onSelect: (epochSeconds: number) => void;
}

/**
 * One relationship type, drawn across the visible window.
 *
 * Spans are bars because a stint on a team occupies time; single-instant facts
 * are marks because a game does not. Both are buttons, so the whole lane is
 * reachable without a mouse and every mark moves the playhead to itself.
 */
export function TimelineLaneRow({
  lane,
  window,
  openEndEpochSeconds,
  widthPx,
  unit,
  selectedEpochSeconds,
  onSelect,
}: TimelineLaneRowProps) {
  const { t: i18nT } = useI18n();
  const clusters = useMemo(
    () => clusterMarkers(lane.events, window, widthPx, MIN_MARKER_GAP_PX),
    [lane.events, widthPx, window],
  );
  const visibleSpans = lane.spans.filter((span) =>
    overlapsWindow(span, window, openEndEpochSeconds),
  );
  // Overlapping stints get their own track rather than being drawn on top of
  // one another, and the lane grows to fit them.
  // Occurrences arrive as open-ended intervals -- a game appearance sets a
  // start and never an end -- so drawing them as bars runs 172 of them to the
  // right edge and overlaps them into a band. Past the density a bar can be
  // read, draw the start instant as a tick instead and leave the name to the
  // tooltip; that is what the data actually says happened.
  const dense = laneIsDense(visibleSpans.length + lane.events.length, widthPx);
  const packed = useMemo(
    () =>
      dense
        ? []
        : packSpans(visibleSpans, window, widthPx, openEndEpochSeconds),
    [dense, openEndEpochSeconds, visibleSpans, widthPx, window],
  );
  const tracks = Math.max(trackCount(packed), 1);
  const laneHeightPx = dense
    ? TRACK_HEIGHT_PX
    : tracks * TRACK_HEIGHT_PX + (tracks - 1) * TRACK_ROW_GAP_PX;

  return (
    <div
      className={`items-start border-t border-border/60 py-1.5 ${TIMELINE_GRID}`}
    >
      <div className="min-w-0 text-label leading-4">
        <span
          data-testid="timeline-lane-label"
          className="break-words font-medium"
        >
          {lane.label}
        </span>
        <span className="block text-caption tabular-nums text-muted-foreground">
          {i18nT("{value0} total", { value0: lane.count })}
        </span>
      </div>
      <div
        data-timeline-track
        className="relative cursor-grab rounded-sm bg-muted/20"
        style={{ height: `${laneHeightPx}px` }}
      >
        {lane.truncated
          ? lane.density.map((bucket) => {
              const left = ratioOf(bucket.startEpochSeconds, window) * 100;
              const right = ratioOf(bucket.endEpochSeconds, window) * 100;
              if (right < 0 || left > 100 || bucket.count === 0) return null;
              return (
                <div
                  key={bucket.startEpochSeconds}
                  aria-hidden
                  style={{
                    left: `${Math.max(left, 0)}%`,
                    width: `${Math.max(Math.min(right, 100) - Math.max(left, 0), 0.4)}%`,
                  }}
                  className="absolute inset-y-0 bg-selection-fill"
                />
              );
            })
          : null}
        {dense
          ? visibleSpans.map((span) => (
              <OccurrenceTick
                key={span.annotation.id}
                span={span}
                window={window}
                unit={unit}
                selectedEpochSeconds={selectedEpochSeconds}
                onSelect={onSelect}
              />
            ))
          : null}
        {packed.map(({ span, track }) => (
          <SpanBar
            key={span.annotation.id}
            span={span}
            track={track}
            widthPx={widthPx}
            window={window}
            openEndEpochSeconds={openEndEpochSeconds}
            unit={unit}
            selectedEpochSeconds={selectedEpochSeconds}
            onSelect={onSelect}
          />
        ))}
        {clusters.map((cluster) => {
          const ratio = ratioOf(cluster.epochSeconds, window);
          if (ratio < -0.02 || ratio > 1.02) return null;
          const first = cluster.items[0];
          const selected = cluster.items.some(
            (item) => item.startEpochSeconds === selectedEpochSeconds,
          );
          const caption =
            cluster.items.length === 1
              ? first.annotation.label
              : i18nT("{value0} at this point", {
                  value0: cluster.items.length,
                });
          return (
            <Tooltip key={cluster.key}>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label={i18nT("{value0}, {value1}", {
                    value0: caption,
                    value1: formatAtUnit(cluster.epochSeconds, unit),
                  })}
                  onClick={() => onSelect(cluster.epochSeconds)}
                  style={{
                    left: `${Math.min(Math.max(ratio, 0), 1) * 100}%`,
                    top: `${TRACK_HEIGHT_PX / 2}px`,
                  }}
                  className={`absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rotate-45 rounded-[1px] border transition-transform hover:scale-150 focus-visible:scale-150 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring ${
                    selected
                      ? "border-primary bg-primary"
                      : "border-primary/70 bg-primary/50"
                  }`}
                />
              </TooltipTrigger>
              <TooltipContent side="top" className="pointer-events-none">
                <div className="text-xs font-medium">{caption}</div>
                <div className="text-caption text-muted-foreground">
                  {formatAtUnit(cluster.epochSeconds, unit)}
                </div>
              </TooltipContent>
            </Tooltip>
          );
        })}
      </div>
    </div>
  );
}

/**
 * One discrete occurrence, as a coloured vertical line.
 *
 * No inline label: at this density a label overlaps its neighbours and reads as
 * one run-on word, which is exactly what a lane of game appearances looked
 * like. The name belongs on hover, where there is room for it.
 */
function OccurrenceTick({
  span,
  window,
  unit,
  selectedEpochSeconds,
  onSelect,
}: {
  span: PlacedAnnotation;
  window: TimeWindow;
  unit: TimeUnit;
  selectedEpochSeconds: number;
  onSelect: (epochSeconds: number) => void;
}) {
  const { t: i18nT } = useI18n();
  const ratio = ratioOf(span.startEpochSeconds, window);
  if (ratio < -0.02 || ratio > 1.02) return null;
  const palette =
    SPAN_COLORS[colorIndexFor(span.annotation, SPAN_COLORS.length)];
  const selected = span.startEpochSeconds === selectedEpochSeconds;
  const stamp = formatAtUnit(span.startEpochSeconds, unit);
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={i18nT("{value0}, {value1}", {
            value0: span.annotation.label,
            value1: stamp,
          })}
          onClick={() => onSelect(span.startEpochSeconds)}
          style={{ left: `${Math.min(Math.max(ratio, 0), 1) * 100}%` }}
          className={`absolute inset-y-0.5 w-[2px] -translate-x-1/2 rounded-[1px] transition-[transform,width] hover:w-[4px] focus-visible:w-[4px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring ${
            selected ? `${palette.tick} w-[3px]` : palette.tick
          } ${selected ? "opacity-100" : "opacity-70 hover:opacity-100"}`}
        />
      </TooltipTrigger>
      <TooltipContent side="top" className="pointer-events-none">
        <div className="text-xs font-medium">{span.annotation.label}</div>
        <div className="text-caption text-muted-foreground">{stamp}</div>
      </TooltipContent>
    </Tooltip>
  );
}

function SpanBar({
  span,
  track,
  widthPx,
  window,
  openEndEpochSeconds,
  unit,
  selectedEpochSeconds,
  onSelect,
}: {
  span: PlacedAnnotation;
  track: number;
  widthPx: number;
  window: TimeWindow;
  openEndEpochSeconds: number;
  unit: TimeUnit;
  selectedEpochSeconds: number;
  onSelect: (epochSeconds: number) => void;
}) {
  const { t: i18nT } = useI18n();
  const interval = occupiedInterval(span, openEndEpochSeconds);
  const left = Math.min(
    Math.max(ratioOf(interval.startEpochSeconds, window), 0),
    1,
  );
  const right = Math.min(
    Math.max(ratioOf(interval.endEpochSeconds, window), 0),
    1,
  );
  const active =
    selectedEpochSeconds >= interval.startEpochSeconds &&
    selectedEpochSeconds <= interval.endEpochSeconds;
  const range = spanRangeLabel(span, unit, i18nT);
  const palette =
    SPAN_COLORS[colorIndexFor(span.annotation, SPAN_COLORS.length)];
  const barWidthPx = Math.max(right - left, 0) * widthPx;
  // A label wider than its bar is what produced "Summit KidsUnited States
  // Military Academy": the text overflowed into its neighbour. Below a
  // readable width the bar carries no text and the tooltip says what it is.
  const showLabel = barWidthPx >= MIN_LABEL_WIDTH_PX;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={i18nT("{value0}, {value1}", {
            value0: span.annotation.label,
            value1: range,
          })}
          // Jumping to the START of a stint is the useful landing: it is where
          // the fact began, and the values beside it are the ones that changed.
          onClick={() => onSelect(interval.startEpochSeconds)}
          style={{
            left: `${left * 100}%`,
            width: `${Math.max(right - left, 0.008) * 100}%`,
            top: `${track * (TRACK_HEIGHT_PX + TRACK_ROW_GAP_PX)}px`,
            height: `${TRACK_HEIGHT_PX}px`,
          }}
          className={`absolute flex items-center overflow-hidden rounded-[3px] border px-1.5 text-left text-caption font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring ${
            active ? palette.active : `${palette.rest} hover:brightness-125`
          }`}
        >
          {showLabel ? (
            <span className="truncate">{span.annotation.label}</span>
          ) : null}
        </button>
      </TooltipTrigger>
      <TooltipContent side="top" className="pointer-events-none">
        <div className="text-xs font-medium">{span.annotation.label}</div>
        <div className="text-caption text-muted-foreground">{range}</div>
      </TooltipContent>
    </Tooltip>
  );
}

/**
 * How long a span held, in words.
 *
 * An unstated bound is said rather than guessed: "since 2023" and
 * "2023 to 2026" are different claims, and drawing both as a closed bar would
 * assert an end date the source never recorded.
 */
function spanRangeLabel(
  span: PlacedAnnotation,
  unit: TimeUnit,
  i18nT: (message: string, values?: Record<string, string | number>) => string,
): string {
  const from = formatAtUnit(span.startEpochSeconds, unit);
  const to =
    span.endEpochSeconds === null
      ? null
      : formatAtUnit(span.endEpochSeconds, unit);
  if (span.annotation.open_start) {
    return i18nT("Through {value0}", { value0: to ?? from });
  }
  if (to === null) return i18nT("Since {value0}", { value0: from });
  if (to === from) return from;
  return i18nT("{value0} to {value1}", { value0: from, value1: to });
}
