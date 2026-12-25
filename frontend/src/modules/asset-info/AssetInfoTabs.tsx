import {
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { cn } from "@/lib/utils";
import { getActiveLocale } from "@/lib/i18n";
import { revealActiveTab } from "./assetInfoTabScroll";

export interface AssetInfoTab {
  id: string;
  label: string;
  count?: number | null;
  content: ReactNode;
}

export function AssetInfoTabs({
  label,
  tabs,
  className,
  panelClassName,
  selectedId,
  onSelect,
}: {
  label: string;
  tabs: AssetInfoTab[];
  className?: string;
  panelClassName?: string;
  selectedId?: string;
  onSelect?: (id: string) => void;
}) {
  const visibleTabs = useMemo(
    () =>
      tabs.filter((tab) => tab.content !== null && tab.content !== undefined),
    [tabs],
  );
  const [localActiveId, setActiveId] = useState(() => visibleTabs[0]?.id ?? "");
  const sectionRef = useRef<HTMLElement | null>(null);
  const revealAfterSelectionRef = useRef(false);
  const activeId = selectedId ?? localActiveId;
  const activeTab =
    visibleTabs.find((tab) => tab.id === activeId) ?? visibleTabs[0] ?? null;
  useLayoutEffect(() => {
    if (!revealAfterSelectionRef.current) return;
    revealAfterSelectionRef.current = false;
    revealActiveTab(sectionRef.current);
  }, [activeTab?.id]);
  if (!activeTab) return null;
  return (
    <section
      ref={sectionRef}
      className={cn(
        "min-w-0 overflow-hidden rounded-lg border border-border bg-background",
        className,
      )}
    >
      <div className="border-b border-border px-3 pt-2">
        <div className="mb-2 flex items-center justify-between gap-3">
          <h2 className="text-sm font-semibold">{label}</h2>
        </div>
        <div
          className="flex min-w-0 gap-1 overflow-x-auto"
          role="tablist"
          aria-label={label}
        >
          {visibleTabs.map((tab) => {
            const active = tab.id === activeTab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  if (tab.id === activeTab.id) {
                    revealActiveTab(sectionRef.current);
                    return;
                  }
                  revealAfterSelectionRef.current = true;
                  setActiveId(tab.id);
                  onSelect?.(tab.id);
                }}
                className={cn(
                  "mb-[-1px] inline-flex shrink-0 items-center gap-1.5 border-b-2 px-2.5 py-1.5 text-xs font-medium",
                  active
                    ? "border-foreground text-foreground"
                    : "border-transparent text-muted-foreground hover:text-foreground",
                )}
              >
                {tab.label}
                {typeof tab.count === "number" ? (
                  <span className="rounded-full bg-muted px-1.5 py-px text-caption text-muted-foreground">
                    {tab.count.toLocaleString(getActiveLocale())}
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>
      </div>
      <div className={cn("min-w-0 p-3", panelClassName)} role="tabpanel">
        {activeTab.content}
      </div>
    </section>
  );
}
