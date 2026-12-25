import {
  IconChevronLeft,
  IconChevronRight,
  IconZoomIn,
  IconZoomOut,
  IconZoomReset,
} from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { useI18n } from "@/lib/i18n";

import type { PlacedTimeline } from "./entityTimelineApi";
import { TimelineLaneRow } from "./TimelineLaneRow";
import { TimelineMediaLane } from "./TimelineMediaLane";
import { TimelineNavigator } from "./TimelineNavigator";
import type { TimelineMediaMarker } from "./timelineMedia";
import { TIMELINE_GRID } from "./timelineLayout";
import {
  calendarTicks,
  formatAtUnit,
  formatTickAtUnit,
  timelineScale,
} from "./timelineScale";
import {
  panWindow,
  ratioOf,
  windowSpan,
  ZOOM_STEP,
  type TimeWindow,
} from "./timelineViewport";
import { useTimelineGestures } from "./useTimelineGestures";

/** Room one axis label needs before the next one would crowd it. */
const TICK_SPACING_PX = 90;

export interface AnnotatedTimelineProps {
  timeline: PlacedTimeline;
  /** Full extent the timeline may show, widened past the annotations by the
   *  caller so values and attached media stay reachable. */
  bounds: TimeWindow;
  selectedEpochSeconds: number;
  onSelect: (epochSeconds: number) => void;
  onClearSelection: () => void;
  hasSelection: boolean;
  media: TimelineMediaMarker[];
  projectId: string | null;
  loading: boolean;
}

/**
 * The entity timeline, handled like an editing timeline: scrub the ruler to
 * move the playhead, drag the rows to pan, pinch or Cmd-scroll to zoom at the
 * pointer, and use the strip underneath to see and move the visible range.
 * The axis relabels itself as the zoom changes, from years down to minutes.
 */
export function AnnotatedTimeline({
  timeline,
  bounds,
  selectedEpochSeconds,
  onSelect,
  onClearSelection,
  hasSelection,
  media,
  projectId,
  loading,
}: AnnotatedTimelineProps) {
  const { t: i18nT } = useI18n();
  const rulerRef = useRef<HTMLDivElement | null>(null);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  const [widthPx, setWidthPx] = useState(640);
  const [view, setView] = useState<TimeWindow>(bounds);

  // A new entity is a new axis. Keying the reset on the bounds rather than on
  // the entity id also re-fits the view when a fresh read widens the range.
  useEffect(() => {
    setView(bounds);
  }, [bounds.startEpochSeconds, bounds.endEpochSeconds]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const element = rulerRef.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const measured = entries[0]?.contentRect.width;
      if (measured && measured > 0) setWidthPx(measured);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const { unit, stepSeconds } = useMemo(
    () => timelineScale(view.startEpochSeconds, view.endEpochSeconds),
    [view.startEpochSeconds, view.endEpochSeconds],
  );
  // Every game on the surface, so a click or scrub lands on the thing the
  // reader was aiming at rather than on the pixel they happened to hit.
  const markers = useMemo(
    () => timeline.lanes.flatMap((lane) => lane.events),
    [timeline.lanes],
  );
  const ticks = useMemo(() => {
    const { epochs, unit: tickUnit } = calendarTicks(
      view,
      Math.floor(widthPx / TICK_SPACING_PX),
    );
    return epochs.map((epoch) => ({
      epoch,
      ratio: ratioOf(epoch, view),
      label: formatTickAtUnit(epoch, tickUnit),
    }));
  }, [view, widthPx]);
  const playheadRatio = ratioOf(selectedEpochSeconds, view);
  const playheadVisible = playheadRatio >= 0 && playheadRatio <= 1;
  const zoomedIn = windowSpan(view) < windowSpan(bounds);
  const gestures = useTimelineGestures({
    rulerRef,
    surfaceRef,
    view,
    setView,
    bounds,
    widthPx,
    markers,
    selectedEpochSeconds,
    stepSeconds,
    onSelect,
  });

  return (
    <div
      data-testid="annotated-timeline"
      className="rounded-md border border-border bg-background"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-border px-3 py-2">
        <div className="min-w-0 flex-1">
          <strong
            data-testid="timeline-effective-label"
            className="block truncate text-sm tabular-nums"
          >
            {hasSelection
              ? formatAtUnit(selectedEpochSeconds, unit)
              : i18nT("Latest ({value0})", {
                  value0: formatAtUnit(selectedEpochSeconds, unit),
                })}
          </strong>
          <span className="text-caption tabular-nums text-muted-foreground">
            {loading
              ? i18nT("Loading")
              : i18nT("{value0} dated connections", {
                  value0: timeline.total,
                })}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <CompactIconButton
            label={i18nT("Earlier")}
            onClick={() =>
              setView((current) => panWindow(current, bounds, -0.25))
            }
            disabled={view.startEpochSeconds <= bounds.startEpochSeconds}
          >
            <IconChevronLeft />
          </CompactIconButton>
          <CompactIconButton
            label={i18nT("Later")}
            onClick={() =>
              setView((current) => panWindow(current, bounds, 0.25))
            }
            disabled={view.endEpochSeconds >= bounds.endEpochSeconds}
          >
            <IconChevronRight />
          </CompactIconButton>
          <span aria-hidden className="mx-1 h-4 w-px bg-border" />
          <CompactIconButton
            label={i18nT("Zoom out")}
            tooltip={i18nT("Zoom out (−)")}
            onClick={() => gestures.zoomAboutPlayhead(1 / ZOOM_STEP)}
            disabled={!zoomedIn}
          >
            <IconZoomOut />
          </CompactIconButton>
          <CompactIconButton
            label={i18nT("Zoom in")}
            tooltip={i18nT("Zoom in (+), or pinch")}
            onClick={() => gestures.zoomAboutPlayhead(ZOOM_STEP)}
            disabled={windowSpan(view) <= 1}
          >
            <IconZoomIn />
          </CompactIconButton>
          <CompactIconButton
            label={i18nT("Show the whole timeline")}
            tooltip={i18nT("Show the whole timeline (\\)")}
            onClick={() => setView(bounds)}
            disabled={!zoomedIn}
          >
            <IconZoomReset />
          </CompactIconButton>
          {hasSelection ? (
            <Button
              variant="outline"
              size="sm"
              className="ml-1 h-7"
              onClick={() => {
                setView(bounds);
                onClearSelection();
              }}
            >
              {i18nT("Back to latest")}
            </Button>
          ) : null}
        </div>
      </div>

      <div
        ref={surfaceRef}
        tabIndex={-1}
        onKeyDown={gestures.onKeyDown}
        {...gestures.surfaceHandlers}
        onPointerCancel={gestures.surfaceHandlers.onPointerUp}
        onWheel={handoffWheelAtBoundary}
        className={`relative max-h-[28rem] min-w-0 overflow-y-auto px-3 py-2 ${
          gestures.panning ? "cursor-grabbing" : ""
        }`}
      >
        <div
          className={`sticky top-0 z-20 bg-background pb-1 ${TIMELINE_GRID}`}
        >
          <div aria-hidden />
          <div
            ref={rulerRef}
            role="slider"
            tabIndex={0}
            aria-label={i18nT("Timeline")}
            aria-valuemin={view.startEpochSeconds}
            aria-valuemax={view.endEpochSeconds}
            aria-valuenow={selectedEpochSeconds}
            aria-valuetext={formatAtUnit(selectedEpochSeconds, unit)}
            {...gestures.rulerHandlers}
            onPointerCancel={gestures.rulerHandlers.onPointerUp}
            onKeyDown={gestures.onKeyDown}
            onDoubleClick={() => setView(bounds)}
            className="relative h-8 cursor-ew-resize touch-none select-none rounded-sm border border-border bg-muted/40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {ticks.map((tick) => (
              <span
                key={tick.epoch}
                aria-hidden
                style={{ left: `${tick.ratio * 100}%` }}
                className="absolute inset-y-0 border-l border-border"
              >
                <span className="absolute bottom-1 left-1 whitespace-nowrap text-caption tabular-nums text-muted-foreground">
                  {tick.label}
                </span>
              </span>
            ))}
            {playheadVisible ? (
              <div
                aria-hidden
                style={{ left: `${playheadRatio * 100}%` }}
                className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-primary"
              >
                <span className="absolute -top-0.5 left-1/2 size-2.5 -translate-x-1/2 rotate-45 rounded-[1px] bg-primary" />
              </div>
            ) : null}
          </div>
        </div>

        <div className="relative">
          {/* Gridlines sit behind the rows; the playhead and marquee above them. */}
          <TrackOverlay>
            {ticks.map((tick) => (
              <span
                key={tick.epoch}
                style={{ left: `${tick.ratio * 100}%` }}
                className="absolute inset-y-0 w-px bg-border"
              />
            ))}
          </TrackOverlay>
          <div className={TIMELINE_GRID}>
            <div aria-hidden />
            <TimelineMediaLane
              markers={media}
              window={view}
              unit={unit}
              projectId={projectId}
              onSelect={onSelect}
            />
          </div>
          {timeline.lanes.map((lane) => (
            <TimelineLaneRow
              key={lane.key}
              lane={lane}
              window={view}
              openEndEpochSeconds={bounds.endEpochSeconds}
              widthPx={widthPx}
              unit={unit}
              selectedEpochSeconds={selectedEpochSeconds}
              onSelect={onSelect}
            />
          ))}
          <TrackOverlay above>
            {playheadVisible ? (
              <span
                style={{ left: `${playheadRatio * 100}%` }}
                className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-primary/70"
              />
            ) : null}
            {gestures.marquee ? (
              <span
                style={{
                  left: `${Math.min(gestures.marquee.from, gestures.marquee.to) * 100}%`,
                  width: `${Math.abs(gestures.marquee.to - gestures.marquee.from) * 100}%`,
                }}
                className="absolute inset-y-0 border-x border-selection-border-strong bg-selection-fill"
              />
            ) : null}
          </TrackOverlay>
        </div>
      </div>

      <div className={`border-t border-border px-3 py-2 ${TIMELINE_GRID}`}>
        <span className="self-center text-caption text-muted-foreground">
          {i18nT("Range")}
        </span>
        <TimelineNavigator
          view={view}
          bounds={bounds}
          selectedEpochSeconds={selectedEpochSeconds}
          onChange={setView}
        />
      </div>

      <TimelineFootnote timeline={timeline} zoomedIn={zoomedIn} />
    </div>
  );
}

/** A layer over the track column only, aligned with the ruler and rows. */
function TrackOverlay({
  above = false,
  children,
}: {
  above?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div
      aria-hidden
      className={`pointer-events-none absolute inset-0 ${above ? "z-10" : ""} ${TIMELINE_GRID}`}
    >
      <div />
      <div className="relative">{children}</div>
    </div>
  );
}

/**
 * What the timeline is not showing, in plain words.
 *
 * A capped lane or an undated file is a hole in the picture, and a timeline
 * that hides its own holes invites a reader to conclude nothing happened.
 */
function TimelineFootnote({
  timeline,
  zoomedIn,
}: {
  timeline: PlacedTimeline;
  zoomedIn: boolean;
}) {
  const { t: i18nT } = useI18n();
  const cappedLanes = timeline.lanes.filter((lane) => lane.truncated);
  const notes: string[] = [
    i18nT(
      "Drag the ruler to move through time. Drag the rows to pan, pinch or ⌘-scroll to zoom, Alt-drag to zoom to a range.",
    ),
  ];
  if (timeline.truncated) {
    notes.push(
      i18nT("This entity has more connections than one timeline can show."),
    );
  }
  if (cappedLanes.length > 0 && !zoomedIn) {
    notes.push(
      i18nT(
        "Shaded areas show where the busiest rows have more than is drawn.",
      ),
    );
  }
  if (timeline.undatedCount > 0) {
    notes.push(
      i18nT(
        "{value0} connections carry no date, so they are not placed here.",
        {
          value0: timeline.undatedCount,
        },
      ),
    );
  }
  return (
    <p className="border-t border-border px-2 py-1 text-caption text-muted-foreground">
      {notes.join(" ")}
    </p>
  );
}
