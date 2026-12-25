import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface TabItem<T extends string> {
  id: T;
  label: ReactNode;
}

/**
 * One-line tab strip with an underline on the current tab. Arrow keys, Home
 * and End move between tabs; only the current tab is in the tab order.
 */
export function TabStrip<T extends string>({
  label,
  tabs,
  value,
  onChange,
  className,
  idPrefix,
}: {
  label: string;
  tabs: TabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  className?: string;
  /**
   * Gives each tab the id `${idPrefix}-tab-${tab.id}` and points it at the
   * panel `${idPrefix}-panel`, so that panel can be labelled by its tab.
   */
  idPrefix?: string;
}) {
  const strip = useRef<HTMLElement>(null);
  const focusTab = (index: number) => {
    onChange(tabs[index].id);
    const tabButtons =
      strip.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
    tabButtons?.[index]?.focus();
  };
  const onKeyDown = (event: KeyboardEvent, index: number) => {
    const last = tabs.length - 1;
    const next =
      event.key === "ArrowRight"
        ? index === last
          ? 0
          : index + 1
        : event.key === "ArrowLeft"
          ? index === 0
            ? last
            : index - 1
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? last
              : null;
    if (next === null) return;
    event.preventDefault();
    focusTab(next);
  };
  return (
    <nav
      ref={strip}
      role="tablist"
      aria-label={label}
      className={cn(
        "flex gap-5 overflow-x-auto [scrollbar-width:none]",
        className,
      )}
    >
      {tabs.map((tab, index) => {
        const selected = tab.id === value;
        return (
          <button
            key={tab.id}
            id={idPrefix ? `${idPrefix}-tab-${tab.id}` : undefined}
            aria-controls={idPrefix ? `${idPrefix}-panel` : undefined}
            type="button"
            role="tab"
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(tab.id)}
            onKeyDown={(event) => onKeyDown(event, index)}
            className={cn(
              "shrink-0 border-b-2 pb-2.5 text-meta font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              selected
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {tab.label}
          </button>
        );
      })}
    </nav>
  );
}
