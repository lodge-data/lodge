import { useCallback, useEffect, useRef, useState } from "react";
import { FILE_TREE_ROW_ACTION_ATTR, FILE_TREE_ROW_ATTR } from "./constants";

const MARQUEE_DRAG_THRESHOLD_PX = 4;

interface ViewportRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface MarqueeCommit {
  hitKeys: string[];
  additive: boolean;
}

export interface MarqueeState {
  rect: ViewportRect;
  hitKeys: string[];
  additive: boolean;
}

interface UseMarqueeSelectionParams {
  enabled: boolean;
  containerRef: React.RefObject<HTMLElement | null>;
  rowRefs: React.RefObject<Map<string, HTMLElement>>;
  rowEligibility: (key: string) => boolean;
  onCommit: (commit: MarqueeCommit) => void;
}

function rectanglesIntersect(a: ViewportRect, b: DOMRect) {
  if (a.left + a.width < b.left) return false;
  if (a.left > b.right) return false;
  if (a.top + a.height < b.top) return false;
  if (a.top > b.bottom) return false;
  return true;
}

export function useMarqueeSelection({
  enabled,
  containerRef,
  rowRefs,
  rowEligibility,
  onCommit,
}: UseMarqueeSelectionParams) {
  const [marquee, setMarquee] = useState<MarqueeState | null>(null);
  const pointerOriginRef = useRef<{
    x: number;
    y: number;
    additive: boolean;
  } | null>(null);
  const activeRef = useRef(false);
  const lastMarqueeRef = useRef<MarqueeState | null>(null);

  const computeHitKeys = useCallback(
    (rect: ViewportRect) => {
      const hits: string[] = [];
      const refs = rowRefs.current;
      if (!refs) return hits;
      refs.forEach((element, key) => {
        if (!element || !rowEligibility(key)) return;
        const bounds = element.getBoundingClientRect();
        if (rectanglesIntersect(rect, bounds)) hits.push(key);
      });
      return hits;
    },
    [rowEligibility, rowRefs],
  );

  useEffect(() => {
    if (!enabled) return undefined;
    const container = containerRef.current;
    if (!container) return undefined;

    function reset() {
      pointerOriginRef.current = null;
      activeRef.current = false;
      lastMarqueeRef.current = null;
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("keydown", onKeyDown);
    }

    function onPointerMove(event: PointerEvent) {
      const origin = pointerOriginRef.current;
      if (!origin) return;
      const dx = event.clientX - origin.x;
      const dy = event.clientY - origin.y;
      if (
        !activeRef.current &&
        Math.hypot(dx, dy) < MARQUEE_DRAG_THRESHOLD_PX
      ) {
        return;
      }
      activeRef.current = true;

      const left = Math.min(origin.x, event.clientX);
      const top = Math.min(origin.y, event.clientY);
      const rect = {
        left,
        top,
        width: Math.abs(dx),
        height: Math.abs(dy),
      };
      const hitKeys = computeHitKeys(rect);
      const next = { rect, hitKeys, additive: origin.additive };
      lastMarqueeRef.current = next;
      setMarquee(next);
    }

    function onPointerUp() {
      const wasActive = activeRef.current;
      const finalState = lastMarqueeRef.current;
      reset();
      setMarquee(null);
      if (!wasActive || !finalState) return;
      onCommit({
        hitKeys: finalState.hitKeys,
        additive: finalState.additive,
      });
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      reset();
      setMarquee(null);
    }

    function onPointerDown(event: PointerEvent) {
      if (event.button !== 0) return;
      const target = event.target as HTMLElement | null;
      if (!target) return;
      const currentContainer = containerRef.current;
      if (!currentContainer || !currentContainer.contains(target)) return;
      if (target.closest(`[${FILE_TREE_ROW_ATTR}]`)) return;
      if (target.closest(`[${FILE_TREE_ROW_ACTION_ATTR}]`)) return;

      event.preventDefault();
      pointerOriginRef.current = {
        x: event.clientX,
        y: event.clientY,
        additive: event.shiftKey || event.metaKey || event.ctrlKey,
      };
      activeRef.current = false;
      window.addEventListener("pointermove", onPointerMove);
      window.addEventListener("pointerup", onPointerUp);
      window.addEventListener("keydown", onKeyDown);
    }

    container.addEventListener("pointerdown", onPointerDown);
    return () => {
      container.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [computeHitKeys, containerRef, enabled, onCommit]);

  return marquee;
}
