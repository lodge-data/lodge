import { useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface SettingsTab {
  key: string;
  label: string;
  content: ReactNode;
}

interface TabbedSettingsProps {
  tabs: SettingsTab[];
  defaultKey?: string;
}

export function TabbedSettings({ tabs, defaultKey }: TabbedSettingsProps) {
  const [active, setActive] = useState<string>(
    defaultKey ?? tabs[0]?.key ?? "",
  );

  const current = tabs.find((t) => t.key === active) ?? tabs[0];

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-1 border-b border-border bg-muted/20 px-3">
        {tabs.map((tab) => (
          <button
            key={tab.key}
            onClick={() => setActive(tab.key)}
            className={cn(
              "border-b-2 px-3 py-2 text-xs transition-colors",
              tab.key === active
                ? "border-foreground font-semibold text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {tab.label}
          </button>
        ))}
      </div>
      <div className="flex-1 overflow-y-auto">{current?.content}</div>
    </div>
  );
}
