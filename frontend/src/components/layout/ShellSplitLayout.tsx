import { useSurfaceActive } from "@/components/ui/surface-activity";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ElementType,
  type FocusEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";
import {
  shellTooltipPosition,
  type ShellTooltipPosition,
} from "./shellTooltipPosition";

const STORAGE_PREFIX = "lodge:shell-split:";

interface ShellSplitLayoutProps {
  id: string;
  sidebar: (collapsed: boolean, toggle: () => void) => ReactNode;
  children: ReactNode;
  defaultPercent: number;
  collapsedPercent: number;
  maxPercent: number;
  minContentPercent?: number;
}

interface ShellTooltipProps {
  label: ReactNode;
  children: ReactNode;
  className?: string;
  /** Visual styling only: placement comes from ``side`` and the trigger. */
  contentClassName?: string;
  container?: "span" | "div";
  /** ``right`` sits beside the trigger, as the icons of a collapsed rail need. */
  side?: "below" | "right";
}

// Keep this tiny chrome tooltip in the shell split chunk so hot workspace and
// info routes do not request the shared tooltip module before first paint.
export function ShellTooltip({
  label,
  children,
  className,
  contentClassName,
  container = "span",
  side = "below",
}: ShellTooltipProps) {
  const surfaceActive = useSurfaceActive();
  const tooltipId = useId();
  const [position, setPosition] = useState<ShellTooltipPosition | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
  const Container = container as ElementType;

  const place = useCallback(() => {
    const rect = triggerRef.current?.getBoundingClientRect();
    if (!rect) return;
    setPosition(
      shellTooltipPosition(rect, side, {
        width: window.innerWidth,
        height: window.innerHeight,
      }),
    );
  }, [side]);

  const hide = useCallback(() => setPosition(null), []);

  useEffect(() => {
    if (!position) return;
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
    };
  }, [hide, position]);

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
              style={position}
              className={cn(
                "pointer-events-none fixed z-[100] w-max whitespace-normal rounded-sm bg-foreground px-2 py-1 text-xs font-medium text-background shadow-md",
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

function clampPercent(
  value: number,
  collapsedPercent: number,
  maxSidebarPercent: number,
  minContentPercent: number,
) {
  const maxByContent = 100 - minContentPercent;
  return Math.min(
    Math.max(value, collapsedPercent),
    Math.min(maxSidebarPercent, maxByContent),
  );
}

function readStoredPercent(
  id: string,
  defaultPercent: number,
  collapsedPercent: number,
  maxPercent: number,
  minContentPercent: number,
) {
  if (typeof localStorage === "undefined") return defaultPercent;
  try {
    const raw = localStorage.getItem(`${STORAGE_PREFIX}${id}`);
    if (!raw) return defaultPercent;
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) return defaultPercent;
    return clampPercent(
      parsed,
      collapsedPercent,
      maxPercent,
      minContentPercent,
    );
  } catch {
    return defaultPercent;
  }
}

export function ShellSplitLayout({
  id,
  sidebar,
  children,
  defaultPercent,
  collapsedPercent,
  maxPercent,
  minContentPercent = 50,
}: ShellSplitLayoutProps) {
  const { t: i18nT } = useI18n();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [sidebarPercent, setSidebarPercent] = useState(() =>
    readStoredPercent(
      id,
      defaultPercent,
      collapsedPercent,
      maxPercent,
      minContentPercent,
    ),
  );
  const collapsed = sidebarPercent <= collapsedPercent + 0.25;
  const storageKey = `${STORAGE_PREFIX}${id}`;

  const setBoundedPercent = useCallback(
    (next: number) => {
      setSidebarPercent(
        clampPercent(next, collapsedPercent, maxPercent, minContentPercent),
      );
    },
    [collapsedPercent, maxPercent, minContentPercent],
  );

  useEffect(() => {
    try {
      localStorage.setItem(storageKey, String(sidebarPercent));
    } catch {
      // Persisting the chrome width is convenience-only. Hardened
      // browsers can deny storage; the current layout should keep
      // working for the session.
    }
  }, [sidebarPercent, storageKey]);

  const toggle = useCallback(() => {
    setBoundedPercent(collapsed ? defaultPercent : collapsedPercent);
  }, [collapsed, collapsedPercent, defaultPercent, setBoundedPercent]);

  const resizeFromClientX = useCallback(
    (clientX: number) => {
      const bounds = containerRef.current?.getBoundingClientRect();
      if (!bounds || bounds.width <= 0) return;
      setBoundedPercent(((clientX - bounds.left) / bounds.width) * 100);
    },
    [setBoundedPercent],
  );

  const onPointerDown = useCallback(
    (event: React.PointerEvent<HTMLButtonElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      resizeFromClientX(event.clientX);
      const onMove = (moveEvent: PointerEvent) => {
        resizeFromClientX(moveEvent.clientX);
      };
      const onUp = () => {
        document.body.classList.remove("cursor-col-resize", "select-none");
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };
      document.body.classList.add("cursor-col-resize", "select-none");
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp, { once: true });
    },
    [resizeFromClientX],
  );

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLButtonElement>) => {
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        setBoundedPercent(sidebarPercent - 1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        setBoundedPercent(sidebarPercent + 1);
      } else if (event.key === "Home") {
        event.preventDefault();
        setBoundedPercent(collapsedPercent);
      } else if (event.key === "End") {
        event.preventDefault();
        setBoundedPercent(maxPercent);
      } else if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        toggle();
      }
    },
    [collapsedPercent, maxPercent, setBoundedPercent, sidebarPercent, toggle],
  );

  const gridTemplateColumns = useMemo(
    () => `${sidebarPercent}% 1px minmax(0, 1fr)`,
    [sidebarPercent],
  );

  return (
    <div
      ref={containerRef}
      className="grid h-full min-h-0 w-full min-w-0"
      style={{ gridTemplateColumns }}
    >
      <div className="min-h-0 min-w-0 overflow-hidden">
        {sidebar(collapsed, toggle)}
      </div>
      <button
        type="button"
        className="relative bg-border transition-colors hover:bg-primary focus-visible:bg-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-label={i18nT("Resize sidebar")}
        role="separator"
        aria-orientation="vertical"
        aria-valuemin={collapsedPercent}
        aria-valuemax={Math.min(maxPercent, 100 - minContentPercent)}
        aria-valuenow={Math.round(sidebarPercent)}
        onPointerDown={onPointerDown}
        onKeyDown={onKeyDown}
        onDoubleClick={toggle}
      >
        <span className="absolute inset-y-0 -left-0.5 -right-0.5 cursor-col-resize" />
      </button>
      <div className="min-h-0 min-w-0 overflow-hidden">{children}</div>
    </div>
  );
}
