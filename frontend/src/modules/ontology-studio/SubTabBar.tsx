import { type ComponentType } from "react";
import { getActiveLocale } from "@/lib/i18n";

// A quiet row of sub-tab pills shared by every studio section: text + icon
// buttons in the shared active fill, optional counts, no admin chrome.
export type SubTabDef<K extends string> = {
  key: K;
  label: string;
  icon?: ComponentType<{ className?: string }>;
  count?: number | null;
};

export function SubTabBar<K extends string>({
  tabs,
  active,
  onSelect,
}: {
  tabs: readonly SubTabDef<K>[];
  active: K;
  onSelect: (key: K) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1 border-b border-border px-3 py-2">
      {tabs.map((tab) => {
        const Icon = tab.icon;
        return (
          <button
            key={tab.key}
            type="button"
            data-active={active === tab.key}
            onClick={() => onSelect(tab.key)}
            className="flex h-7 items-center gap-1.5 rounded-full px-3 text-label font-medium text-muted-foreground transition-colors duration-150 hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring data-[active=true]:bg-surface-active data-[active=true]:text-primary"
          >
            {Icon ? <Icon className="h-4 w-4" /> : null}
            {tab.label}
            {typeof tab.count === "number" && tab.count > 0 ? (
              <span className="text-caption tabular-nums opacity-70">
                {tab.count.toLocaleString(getActiveLocale())}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
