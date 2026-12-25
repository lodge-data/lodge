import { useSurfaceActive } from "@/components/ui/surface-activity";
import {
  useCallback,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ElementType,
  type FocusEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils";

interface LightweightTooltipProps {
  label: ReactNode;
  children: ReactNode;
  className?: string;
  contentClassName?: string;
  container?: "span" | "div";
}

/** Gap below the trigger, breathing room kept against the viewport edge, and
 *  the width a label wraps within. */
const OFFSET = 4;
const VIEWPORT_PADDING = 8;
const MAX_WIDTH = 288;

interface Position {
  top: number;
  /** Right edge of the bubble, in viewport coordinates. */
  right: number;
}

/** Lightweight hover/focus tooltip for hot-path icon actions.
 *
 * This is intentionally smaller than the Radix/Floating UI tooltip stack.
 * Use it only where a compact action needs a simple label and the trigger is
 * already positioned in stable chrome.
 *
 * The bubble renders through a portal at fixed coordinates rather than as an
 * absolutely-positioned child. Lodge toolbars routinely sit inside panels that
 * clip their overflow, which sliced long tooltips off at both ends.
 */
export function LightweightTooltip({
  label,
  children,
  className,
  contentClassName,
  container = "span",
}: LightweightTooltipProps) {
  const surfaceActive = useSurfaceActive();
  const tooltipId = useId();
  const [position, setPosition] = useState<Position | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);

  const Container = container as ElementType;

  const place = useCallback(() => {
    const rect = triggerRef.current?.getBoundingClientRect();
    if (!rect) return;
    setPosition({ top: rect.bottom + OFFSET, right: rect.right });
  }, []);

  const hide = useCallback(() => setPosition(null), []);

  // A tooltip anchored to a trigger near the right edge would otherwise open
  // off-screen; scrolling moves the trigger out from under it.
  useLayoutEffect(() => {
    if (!position) return;
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
    };
  }, [position, hide]);

  function handleFocus(event: FocusEvent<HTMLElement>) {
    if (event.currentTarget.contains(event.target)) place();
  }

  function handleBlur(event: FocusEvent<HTMLElement>) {
    if (!event.currentTarget.contains(event.relatedTarget)) hide();
  }

  return (
    <Container
      ref={triggerRef}
      className={cn("relative inline-flex", className)}
      aria-describedby={position ? tooltipId : undefined}
      onPointerEnter={place}
      onPointerLeave={hide}
      onFocusCapture={handleFocus}
      onBlurCapture={handleBlur}
    >
      {children}
      {position && surfaceActive
        ? createPortal(
            <span
              id={tooltipId}
              role="tooltip"
              style={{
                top: position.top,
                // Anchor the bubble's right edge to the trigger's, but never
                // let it start left of the viewport padding.
                right: Math.max(VIEWPORT_PADDING, window.innerWidth - position.right),
                maxWidth: MAX_WIDTH,
              }}
              className={cn(
                "pointer-events-none fixed z-[100] rounded-md bg-foreground px-2 py-1",
                "text-xs font-medium text-background shadow-md",
                // Long labels wrap inside the max width instead of running off
                // the edge, which is what nowrap did.
                "whitespace-normal",
                contentClassName,
              )}
            >
              {label}
            </span>,
            document.body,
          )
        : null}
    </Container>
  );
}
