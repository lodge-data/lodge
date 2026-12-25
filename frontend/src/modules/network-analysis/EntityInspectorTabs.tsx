import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

export type EntityInspectorTab = "overview" | "actions" | "simulation";

export function EntityInspectorTabs({
  active,
  showActions,
  showSimulation,
  onChange,
}: {
  active: EntityInspectorTab;
  showActions: boolean;
  showSimulation: boolean;
  onChange: (tab: EntityInspectorTab) => void;
}) {
  const { t: i18nT } = useI18n();
  const tabs: EntityInspectorTab[] = [
    "overview",
    ...(showActions ? (["actions"] as const) : []),
    ...(showSimulation ? (["simulation"] as const) : []),
  ];
  return (
    <div
      className="flex border-b border-border bg-background px-2"
      role="tablist"
      aria-label={i18nT("Item inspector")}
    >
      {tabs.map((tab) => (
        <button
          key={tab}
          type="button"
          role="tab"
          aria-selected={active === tab}
          className={cn(
            "border-b-2 px-2 py-1.5 text-caption font-medium capitalize",
            active === tab
              ? "border-primary text-foreground"
              : "border-transparent text-muted-foreground hover:text-foreground",
          )}
          onClick={() => onChange(tab)}
        >
          {tab}
        </button>
      ))}
    </div>
  );
}
