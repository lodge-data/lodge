import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { IconMaximize, IconMinimize } from "@tabler/icons-react";
import { toast } from "sonner";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { defineSourceText } from "@/lib/i18n";
import "./workspaceFullscreen.css";

/** Keep the workspace DOM mounted; fullscreen must not reset editors or frames. */
export function WorkspaceFullscreen({
  chrome,
  children,
}: {
  chrome: ReactNode;
  children: ReactNode;
}) {
  const [active, setActive] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const frame = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const hideTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const ownsBrowserFullscreen = useRef(false);
  const mounted = useRef(true);
  const requested = useRef(false);

  const clearHide = useCallback(() => {
    if (hideTimer.current !== null) clearTimeout(hideTimer.current);
    hideTimer.current = null;
  }, []);
  const reveal = useCallback(() => {
    clearHide();
    setRevealed(true);
  }, [clearHide]);
  const hideSoon = useCallback(() => {
    clearHide();
    hideTimer.current = setTimeout(() => setRevealed(false), 450);
  }, [clearHide]);

  const exit = useCallback(() => {
    requested.current = false;
    clearHide();
    setActive(false);
    setRevealed(false);
    if (ownsBrowserFullscreen.current && document.fullscreenElement) {
      ownsBrowserFullscreen.current = false;
      void document.exitFullscreen().catch(() => {
        toast.error(defineSourceText("Use Escape to exit browser fullscreen."));
      });
    }
    toggle.current?.focus({ preventScroll: true });
  }, [clearHide]);

  async function enter() {
    requested.current = true;
    setActive(true);
    setRevealed(false);
    frame.current?.focus({ preventScroll: true });
    // Fullscreen the document so body-portaled menus and dialogs remain usable.
    // Browsers without the API still get the chrome-free workspace layout.
    if (!document.fullscreenElement && document.fullscreenEnabled) {
      try {
        await document.documentElement.requestFullscreen();
        if (!mounted.current || !requested.current) {
          await document.exitFullscreen();
          return;
        }
        ownsBrowserFullscreen.current = true;
      } catch {
        toast.info(
          defineSourceText(
            "Browser fullscreen is unavailable. Workspace controls are hidden; move to the top to show them.",
          ),
        );
      }
    }
  }

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      requested.current = false;
      clearHide();
      if (ownsBrowserFullscreen.current && document.fullscreenElement) {
        void document.exitFullscreen().catch(() => {
          toast.error(
            defineSourceText("Use Escape to exit browser fullscreen."),
          );
        });
      }
    };
  }, [clearHide]);

  useEffect(() => {
    if (!active) return;
    // Hide the surrounding shell from keyboard and assistive technology while
    // leaving portals at document.body available to the workspace.
    const siblings: { element: HTMLElement; inert: boolean }[] = [];
    let current: HTMLElement | null = frame.current;
    while (current?.parentElement && current.parentElement !== document.body) {
      for (const sibling of current.parentElement.children) {
        if (sibling !== current && sibling instanceof HTMLElement) {
          siblings.push({ element: sibling, inert: sibling.inert });
          sibling.inert = true;
        }
      }
      current = current.parentElement;
    }
    function onKey(event: KeyboardEvent) {
      if (
        event.key === "Escape" &&
        !event.defaultPrevented &&
        !document.querySelector('[role="dialog"], [role="menu"]')
      )
        exit();
    }
    function onFullscreenChange() {
      if (!document.fullscreenElement && ownsBrowserFullscreen.current) {
        ownsBrowserFullscreen.current = false;
        exit();
      }
    }
    window.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFullscreenChange);
    return () => {
      siblings.forEach(({ element, inert }) => {
        element.inert = inert;
      });
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("fullscreenchange", onFullscreenChange);
    };
  }, [active, exit]);

  const label = active
    ? defineSourceText("Exit fullscreen")
    : defineSourceText("Fullscreen workspace");
  const Icon = active ? IconMinimize : IconMaximize;
  return (
    <div
      ref={frame}
      tabIndex={-1}
      className="workspace-fullscreen flex h-full min-h-0 flex-col bg-background"
      data-fullscreen={active}
      data-controls-revealed={revealed}
      onClickCapture={(event) => {
        if (
          active &&
          event.target instanceof Element &&
          event.target.closest("[data-workspace-reveal-shell]")
        )
          exit();
      }}
      onPointerOver={(event) => {
        if (!active || !(event.target instanceof Element)) return;
        if (
          event.target.closest(
            "[data-workspace-toolbar], .workspace-fullscreen-chrome",
          )
        )
          reveal();
        else hideSoon();
      }}
      onPointerLeave={() => {
        if (active) hideSoon();
      }}
    >
      {active && (
        <button
          type="button"
          className="workspace-fullscreen-edge"
          aria-label={defineSourceText("Show workspace controls")}
          onPointerEnter={reveal}
          onFocus={reveal}
          onClick={reveal}
        />
      )}
      <div
        className={`workspace-fullscreen-chrome flex min-w-0 shrink-0 ${chrome ? "items-stretch bg-muted" : "items-center border-b border-border bg-background"}`}
        onPointerEnter={() => {
          if (active) reveal();
        }}
        onPointerLeave={() => {
          if (active) hideSoon();
        }}
      >
        {chrome}
        <ShellTooltip label={label} className="ml-auto shrink-0">
          <button
            ref={toggle}
            type="button"
            aria-label={label}
            aria-pressed={active}
            onClick={() => {
              if (active) exit();
              else void enter();
            }}
            className="m-1 inline-flex size-7 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Icon size={16} />
          </button>
        </ShellTooltip>
      </div>
      {children}
    </div>
  );
}
