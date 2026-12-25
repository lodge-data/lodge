import { useRef, type PointerEvent } from "react";

import { useI18n } from "@/lib/i18n";

import {
  centerWindowAt,
  clampWindow,
  epochAtRatio,
  ratioOf,
  resizeWindowEdge,
  windowSpan,
  type TimeWindow,
} from "./timelineViewport";

type NavDrag = { kind: "move"; lastRatio: number } | { kind: "start" | "end" };

/**
 * The whole range in one strip, with a handle for the part on screen: drag the
 * handle to pan, drag either end of it to zoom, click elsewhere to jump there,
 * double-click to see everything. The zoom scroll bar of an editing timeline.
 */
export function TimelineNavigator({
  view,
  bounds,
  selectedEpochSeconds,
  onChange,
}: {
  view: TimeWindow;
  bounds: TimeWindow;
  selectedEpochSeconds: number;
  onChange: (next: TimeWindow) => void;
}) {
  const { t: i18nT } = useI18n();
  const stripRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<NavDrag | null>(null);
  if (windowSpan(bounds) <= 0) return null;

  const left = Math.max(ratioOf(view.startEpochSeconds, bounds), 0);
  const right = Math.min(ratioOf(view.endEpochSeconds, bounds), 1);
  const playhead = ratioOf(selectedEpochSeconds, bounds);

  const ratioAt = (clientX: number) => {
    const rect = stripRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return 0;
    return Math.min(Math.max((clientX - rect.left) / rect.width, 0), 1);
  };

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const handle = (event.target as HTMLElement).dataset.navHandle;
    const ratio = ratioAt(event.clientX);
    if (handle === "start" || handle === "end") {
      dragRef.current = { kind: handle };
      return;
    }
    if (ratio < left || ratio > right) {
      onChange(centerWindowAt(view, bounds, epochAtRatio(ratio, bounds)));
    }
    dragRef.current = { kind: "move", lastRatio: ratio };
  };

  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    const ratio = ratioAt(event.clientX);
    if (drag.kind === "move") {
      const shift = (ratio - drag.lastRatio) * windowSpan(bounds);
      drag.lastRatio = ratio;
      onChange(
        clampWindow(
          {
            startEpochSeconds: view.startEpochSeconds + shift,
            endEpochSeconds: view.endEpochSeconds + shift,
          },
          bounds,
        ),
      );
      return;
    }
    onChange(
      resizeWindowEdge(view, bounds, drag.kind, epochAtRatio(ratio, bounds)),
    );
  };

  const onPointerUp = (event: PointerEvent<HTMLDivElement>) => {
    dragRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  return (
    <div
      ref={stripRef}
      role="group"
      aria-label={i18nT("Visible range")}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onDoubleClick={() => onChange(bounds)}
      className="relative h-4 cursor-pointer touch-none select-none rounded-sm bg-muted/60"
    >
      {playhead >= 0 && playhead <= 1 ? (
        <span
          aria-hidden
          style={{ left: `${playhead * 100}%` }}
          className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-primary/70"
        />
      ) : null}
      <div
        style={{
          left: `${left * 100}%`,
          width: `${Math.max(right - left, 0.01) * 100}%`,
        }}
        className="absolute inset-y-0 cursor-grab rounded-sm border border-foreground/40 bg-foreground/10 active:cursor-grabbing"
      >
        <span
          data-nav-handle="start"
          aria-hidden
          className="absolute inset-y-0 -left-1 w-2.5 cursor-ew-resize rounded-l-sm bg-foreground/40"
        />
        <span
          data-nav-handle="end"
          aria-hidden
          className="absolute inset-y-0 -right-1 w-2.5 cursor-ew-resize rounded-r-sm bg-foreground/40"
        />
      </div>
    </div>
  );
}
