import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type KeyboardEvent,
  type PointerEvent,
  type RefObject,
  type SetStateAction,
} from "react";

import {
  brushWindow,
  epochAtRatio,
  nearestAnnotation,
  panWindow,
  wheelZoomFactor,
  windowSpan,
  zoomWindow,
  ZOOM_STEP,
  type PlacedAnnotation,
  type TimeWindow,
} from "./timelineViewport";

/** Below this many pixels a drag was a click that wobbled. */
const DRAG_MIN_PX = 4;
/** How near a game a click or scrub has to land to snap onto it. */
const SNAP_PX = 8;

type Drag =
  | { kind: "scrub" }
  | { kind: "pan"; lastRatio: number; startX: number; moved: boolean }
  | { kind: "marquee"; startRatio: number; startX: number; moved: boolean };

/**
 * Editing-timeline gestures, the way Premiere and its peers behave:
 *
 * - the ruler scrubs the playhead (click or drag), snapping onto nearby games;
 * - dragging the rows pans; Alt- or Shift-dragging them marquee-zooms;
 * - pinch or Cmd/Ctrl/Alt + wheel zooms at the pointer, a sideways swipe or
 *   Shift + wheel pans, a plain wheel over the ruler zooms, and a plain wheel
 *   over the rows is left to scroll the page;
 * - arrows step the playhead, Shift steps ten, +/- zoom about the playhead,
 *   backslash fits everything, Home/End jump to the edges.
 */
export function useTimelineGestures({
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
}: {
  rulerRef: RefObject<HTMLDivElement | null>;
  surfaceRef: RefObject<HTMLDivElement | null>;
  view: TimeWindow;
  setView: Dispatch<SetStateAction<TimeWindow>>;
  bounds: TimeWindow;
  widthPx: number;
  markers: PlacedAnnotation[];
  selectedEpochSeconds: number;
  stepSeconds: number;
  onSelect: (epochSeconds: number) => void;
}) {
  const dragRef = useRef<Drag | null>(null);
  const [marquee, setMarquee] = useState<{ from: number; to: number } | null>(
    null,
  );
  const [panning, setPanning] = useState(false);

  /** 0..1 across the track column, shared by the ruler and every row. */
  const ratioAt = useCallback(
    (clientX: number): number => {
      const rect = rulerRef.current?.getBoundingClientRect();
      if (!rect || rect.width <= 0) return 0;
      return Math.min(Math.max((clientX - rect.left) / rect.width, 0), 1);
    },
    [rulerRef],
  );

  const snappedEpochAt = (clientX: number): number => {
    const epoch = epochAtRatio(ratioAt(clientX), view);
    const tolerance = (SNAP_PX / Math.max(widthPx, 1)) * windowSpan(view);
    return (
      nearestAnnotation(markers, epoch, tolerance)?.startEpochSeconds ?? epoch
    );
  };

  // Registered by hand because React's wheel listener is passive and could not
  // stop the page from scrolling under a zoom.
  useEffect(() => {
    const surface = surfaceRef.current;
    if (!surface) return;
    const onWheel = (event: WheelEvent) => {
      if (windowSpan(bounds) <= 0) return;
      const overRuler =
        rulerRef.current?.contains(event.target as Node) ?? false;
      const sideways =
        event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY);
      // Trackpad pinch arrives as ctrlKey + wheel.
      const zoomGesture = event.ctrlKey || event.metaKey || event.altKey;
      if (zoomGesture || (overRuler && !sideways)) {
        event.preventDefault();
        const focus = ratioAt(event.clientX);
        const factor = wheelZoomFactor(event.deltaY, event.deltaMode);
        setView((current) => zoomWindow(current, bounds, factor, focus));
        return;
      }
      if (sideways) {
        event.preventDefault();
        const delta = event.shiftKey ? event.deltaY : event.deltaX;
        setView((current) =>
          panWindow(current, bounds, delta / Math.max(widthPx, 1)),
        );
      }
      // A plain vertical wheel over the rows scrolls them and then the page.
    };
    surface.addEventListener("wheel", onWheel, { passive: false });
    return () => surface.removeEventListener("wheel", onWheel);
  }, [bounds, ratioAt, rulerRef, setView, surfaceRef, widthPx]);

  const release = (event: PointerEvent<HTMLElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  const rulerHandlers = {
    onPointerDown: (event: PointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      dragRef.current = { kind: "scrub" };
      onSelect(snappedEpochAt(event.clientX));
    },
    onPointerMove: (event: PointerEvent<HTMLDivElement>) => {
      if (dragRef.current?.kind !== "scrub") return;
      onSelect(snappedEpochAt(event.clientX));
    },
    onPointerUp: (event: PointerEvent<HTMLDivElement>) => {
      dragRef.current = null;
      release(event);
    },
  };

  const surfaceHandlers = {
    onPointerDown: (event: PointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      const target = event.target as HTMLElement;
      // Bars, games and the ruler handle their own clicks.
      if (target.closest("button") || rulerRef.current?.contains(target))
        return;
      if (!target.closest("[data-timeline-track]")) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      const ratio = ratioAt(event.clientX);
      dragRef.current =
        event.altKey || event.shiftKey
          ? {
              kind: "marquee",
              startRatio: ratio,
              startX: event.clientX,
              moved: false,
            }
          : {
              kind: "pan",
              lastRatio: ratio,
              startX: event.clientX,
              moved: false,
            };
    },
    onPointerMove: (event: PointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current;
      if (!drag || drag.kind === "scrub") return;
      if (Math.abs(event.clientX - drag.startX) > DRAG_MIN_PX)
        drag.moved = true;
      if (!drag.moved) return;
      const ratio = ratioAt(event.clientX);
      if (drag.kind === "pan") {
        setPanning(true);
        const delta = drag.lastRatio - ratio;
        drag.lastRatio = ratio;
        setView((current) => panWindow(current, bounds, delta));
        return;
      }
      setMarquee({ from: drag.startRatio, to: ratio });
    },
    onPointerUp: (event: PointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current;
      dragRef.current = null;
      setMarquee(null);
      setPanning(false);
      release(event);
      if (!drag || drag.kind === "scrub") return;
      if (!drag.moved) {
        onSelect(snappedEpochAt(event.clientX));
        return;
      }
      if (drag.kind === "marquee") {
        const next = brushWindow(
          drag.startRatio,
          ratioAt(event.clientX),
          view,
          bounds,
        );
        if (next) setView(next);
      }
    },
  };

  const zoomAboutPlayhead = (factor: number) =>
    setView((current) => {
      const ratio =
        (selectedEpochSeconds - current.startEpochSeconds) /
        Math.max(windowSpan(current), 1);
      return zoomWindow(
        current,
        bounds,
        factor,
        ratio >= 0 && ratio <= 1 ? ratio : 0.5,
      );
    });

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    const step = event.shiftKey ? stepSeconds * 10 : stepSeconds;
    const actions: Record<string, () => void> = {
      ArrowLeft: () => onSelect(selectedEpochSeconds - step),
      ArrowRight: () => onSelect(selectedEpochSeconds + step),
      Home: () => onSelect(view.startEpochSeconds),
      End: () => onSelect(view.endEpochSeconds),
      "+": () => zoomAboutPlayhead(ZOOM_STEP),
      "=": () => zoomAboutPlayhead(ZOOM_STEP),
      "-": () => zoomAboutPlayhead(1 / ZOOM_STEP),
      "\\": () => setView(bounds),
      "0": () => setView(bounds),
    };
    const action = actions[event.key];
    if (!action) return;
    event.preventDefault();
    action();
  };

  return {
    rulerHandlers,
    surfaceHandlers,
    marquee,
    panning,
    onKeyDown,
    zoomAboutPlayhead,
  };
}
