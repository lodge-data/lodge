// `@lodge/layout` for App Workspace apps: the frame of a multi-section app.
// This file is compiled into the host for its tests and also served verbatim
// to the app bundler (see appLayoutModule.ts), so it imports only React and
// styles itself from the theme tokens the host sends into every app frame.
import React, {
  createElement,
  isValidElement,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentType,
  type KeyboardEvent,
  type ReactNode,
} from "react";

/** A lucide-react icon component, or an element the app already sized. */
export type AppShellIcon = ComponentType<{ size?: number; "aria-hidden"?: boolean }> | ReactNode;

export interface AppShellSection {
  id: string;
  label: string;
  icon: AppShellIcon;
  /** A real count of what the section holds; omitted when there is none. */
  count?: number;
  /** Sections sharing a group render together under its label. */
  group?: string;
  /** The count needs attention: it renders in the destructive color. */
  alert?: boolean;
}

export interface AppShellProps {
  title: string;
  icon?: AppShellIcon;
  sections: readonly AppShellSection[];
  value: string;
  onChange: (id: string) => void;
  /**
   * Shown as the content heading; defaults to the active section's label.
   * Pass false when every section draws its own title, so it is not shown twice.
   */
  heading?: ReactNode | false;
  /** Filters and actions for the open section, right of the heading. */
  toolbar?: ReactNode;
  /** Full-width status under the heading, such as loading progress or an error. */
  banner?: ReactNode;
  /** Pad the content area. Turn off for full-bleed content such as a map. */
  padded?: boolean;
  /** Width below which the sidebar starts as an icon rail. */
  railBelow?: number;
  children: ReactNode;
}

const SHELL_CSS = `
.lodge-shell { display: flex; height: 100vh; min-height: 0; width: 100%; overflow: hidden; background: var(--background); color: var(--foreground); }
.lodge-shell__nav { flex: none; display: flex; flex-direction: column; width: 220px; min-height: 0; background: var(--sidebar, var(--muted)); color: var(--sidebar-foreground, var(--foreground)); border-right: 1px solid var(--sidebar-border, var(--border)); }
.lodge-shell[data-rail="true"] .lodge-shell__nav { width: 52px; }
.lodge-shell__head { display: flex; align-items: center; gap: 8px; height: 48px; padding: 0 8px 0 16px; flex: none; }
.lodge-shell[data-rail="true"] .lodge-shell__head { justify-content: center; padding: 0; }
.lodge-shell__title { flex: 1; min-width: 0; font-weight: 600; font-size: 14px; overflow-wrap: anywhere; line-height: 1.2; }
.lodge-shell__list { flex: 1; min-height: 0; overflow-y: auto; padding: 4px 8px 12px; display: flex; flex-direction: column; gap: 2px; }
.lodge-shell[data-rail="true"] .lodge-shell__list { align-items: center; padding: 4px 6px 12px; }
.lodge-shell__group { padding: 12px 8px 4px; font-size: 11px; color: var(--muted-foreground); }
.lodge-shell__divider { width: 24px; height: 1px; margin: 8px 0; background: var(--sidebar-border, var(--border)); flex: none; }
.lodge-shell__item { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 30px; padding: 5px 8px; border: 0; border-radius: 6px; background: transparent; color: inherit; font: inherit; font-size: 13px; text-align: left; cursor: pointer; }
.lodge-shell__item:hover { background: color-mix(in oklab, var(--sidebar-accent, var(--accent)) 60%, transparent); }
.lodge-shell__item:focus-visible, .lodge-shell__toggle:focus-visible { outline: 2px solid var(--sidebar-ring, var(--ring)); outline-offset: 1px; }
.lodge-shell__item[aria-current="page"] { background: var(--sidebar-accent, var(--accent)); color: var(--sidebar-accent-foreground, var(--accent-foreground)); font-weight: 500; }
.lodge-shell[data-rail="true"] .lodge-shell__item { width: 36px; justify-content: center; padding: 7px 0; }
.lodge-shell__label { flex: 1; min-width: 0; overflow-wrap: anywhere; line-height: 1.25; }
.lodge-shell__count { flex: none; color: var(--muted-foreground); font-size: 12px; font-variant-numeric: tabular-nums; }
.lodge-shell__count[data-alert="true"] { color: var(--destructive); font-weight: 600; }
.lodge-shell[data-rail="true"] .lodge-shell__item[data-alert="true"] .lodge-shell__icon { color: var(--destructive); }
.lodge-shell__icon { display: inline-flex; flex: none; width: 16px; height: 16px; align-items: center; justify-content: center; }
.lodge-shell__toggle { display: inline-flex; flex: none; align-items: center; justify-content: center; width: 28px; height: 28px; border: 0; border-radius: 6px; background: transparent; color: var(--muted-foreground); cursor: pointer; }
.lodge-shell__toggle:hover { background: color-mix(in oklab, var(--sidebar-accent, var(--accent)) 60%, transparent); color: inherit; }
.lodge-shell__tip { position: fixed; z-index: 50; padding: 3px 8px; border-radius: 5px; border: 1px solid var(--border); background: var(--popover); color: var(--popover-foreground); font-size: 12px; white-space: nowrap; pointer-events: none; transform: translateY(-50%); }
.lodge-shell__main { flex: 1; min-width: 0; display: flex; flex-direction: column; min-height: 0; }
.lodge-shell__bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; min-height: 48px; padding: 8px 20px; border-bottom: 1px solid var(--border); flex: none; }
.lodge-shell__heading { margin: 0 auto 0 0; font-size: 15px; font-weight: 600; }
.lodge-shell__tools:first-child { margin-left: auto; }
.lodge-shell__tools { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.lodge-shell__banner { flex: none; }
.lodge-shell__content { flex: 1; min-height: 0; overflow-y: auto; }
.lodge-shell__content[data-padded="true"] { padding: 16px 20px; }
`;

function renderIcon(icon: AppShellIcon | undefined): ReactNode {
  if (icon === undefined || icon === null || icon === false) return null;
  if (isValidElement(icon)) return icon;
  if (typeof icon === "function" || (typeof icon === "object" && "render" in icon)) {
    return createElement(icon as ComponentType<{ size?: number; "aria-hidden"?: boolean }>, {
      size: 16,
      "aria-hidden": true,
    });
  }
  return icon as ReactNode;
}

function PanelIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M9 3v18" />
    </svg>
  );
}

function useNarrow(ref: React.RefObject<HTMLElement | null>, below: number): boolean {
  const [narrow, setNarrow] = useState(false);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return undefined;
    const measure = () => setNarrow(element.getBoundingClientRect().width < below);
    measure();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure);
      return () => window.removeEventListener("resize", measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, below]);
  return narrow;
}

function countText(count: number | undefined): string | null {
  return typeof count === "number" && Number.isFinite(count) ? count.toLocaleString() : null;
}

type Tip = { text: string; top: number; left: number };

export function AppShell({
  title,
  icon,
  sections,
  value,
  onChange,
  heading,
  toolbar,
  banner,
  padded = true,
  railBelow = 900,
  children,
}: AppShellProps) {
  const shellRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const narrow = useNarrow(shellRef, railBelow);
  const [override, setOverride] = useState<boolean | null>(null);
  const [tip, setTip] = useState<Tip | null>(null);
  const rail = override ?? narrow;

  // A width change past the breakpoint hands control back to the width.
  useEffect(() => setOverride(null), [narrow]);
  useEffect(() => {
    if (!rail) setTip(null);
  }, [rail]);

  const showTip = useCallback(
    (target: HTMLElement, text: string) => {
      if (!rail) return;
      const box = target.getBoundingClientRect();
      setTip({ text, top: box.top + box.height / 2, left: box.right + 8 });
    },
    [rail],
  );

  const onListKeyDown = useCallback((event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp" && event.key !== "Home" && event.key !== "End") return;
    const items = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>(".lodge-shell__item") ?? []);
    if (items.length === 0) return;
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? items.length - 1
          : event.key === "ArrowDown"
            ? (at + 1) % items.length
            : (at - 1 + items.length) % items.length;
    event.preventDefault();
    items[next].focus();
  }, []);

  const active = sections.find((section) => section.id === value);
  const rows: ReactNode[] = [];
  let group: string | undefined;
  sections.forEach((section, index) => {
    if (section.group !== group) {
      group = section.group;
      if (rail) {
        if (index > 0) rows.push(<div key={"divider-" + index} className="lodge-shell__divider" aria-hidden="true" />);
      } else if (group) {
        rows.push(
          <div key={"group-" + index} className="lodge-shell__group" role="presentation">
            {group}
          </div>,
        );
      }
    }
    const count = countText(section.count);
    const alert = section.alert === true && count !== null;
    const name =
      count === null ? section.label : section.label + ", " + count + (alert ? ", needs attention" : "");
    rows.push(
      <button
        key={section.id}
        type="button"
        className="lodge-shell__item"
        aria-current={section.id === value ? "page" : undefined}
        data-alert={alert ? "true" : undefined}
        aria-label={rail ? name : undefined}
        onClick={() => onChange(section.id)}
        onMouseEnter={(event) => showTip(event.currentTarget, name)}
        onMouseLeave={() => setTip(null)}
        onFocus={(event) => showTip(event.currentTarget, name)}
        onBlur={() => setTip(null)}
      >
        <span className="lodge-shell__icon">{renderIcon(section.icon)}</span>
        {!rail && <span className="lodge-shell__label">{section.label}</span>}
        {!rail && count !== null && (
          <span className="lodge-shell__count" data-alert={alert ? "true" : undefined}>
            {count}
          </span>
        )}
      </button>,
    );
  });

  const showHeading = heading !== false;
  const hasToolbar = toolbar !== undefined && toolbar !== null && toolbar !== false;
  const toggleLabel = rail ? "Expand sidebar" : "Collapse sidebar";
  return (
    <div ref={shellRef} className="lodge-shell" data-rail={rail ? "true" : "false"}>
      <style>{SHELL_CSS}</style>
      <nav className="lodge-shell__nav" aria-label={title}>
        <div className="lodge-shell__head">
          {!rail && icon !== undefined && <span className="lodge-shell__icon">{renderIcon(icon)}</span>}
          {!rail && <span className="lodge-shell__title">{title}</span>}
          <button
            type="button"
            className="lodge-shell__toggle"
            aria-label={toggleLabel}
            aria-expanded={!rail}
            title={toggleLabel}
            onClick={() => setOverride(!rail)}
          >
            <PanelIcon />
          </button>
        </div>
        <div ref={listRef} className="lodge-shell__list" onKeyDown={onListKeyDown}>
          {rows}
        </div>
      </nav>
      <div className="lodge-shell__main">
        {(showHeading || hasToolbar) && (
          <div className="lodge-shell__bar">
            {showHeading && <h1 className="lodge-shell__heading">{heading ?? active?.label ?? title}</h1>}
            {hasToolbar && <div className="lodge-shell__tools">{toolbar}</div>}
          </div>
        )}
        {banner !== undefined && banner !== null && banner !== false && <div className="lodge-shell__banner">{banner}</div>}
        {/* Public contract: apps scroll this element (".lodge-shell__content") to
            move the page, since the document itself never scrolls. */}
        <main className="lodge-shell__content" data-padded={padded ? "true" : "false"}>
          {children}
        </main>
      </div>
      {tip && (
        <div role="tooltip" className="lodge-shell__tip" style={{ top: tip.top, left: tip.left }}>
          {tip.text}
        </div>
      )}
    </div>
  );
}
