import type { TransformEditorTab } from "./types";
import { useI18n } from "@/lib/i18n";

const TRANSFORM_EDITOR_TABS: TransformEditorTab[] = [
  "editor",
  "tests",
  "versions",
  "lineage",
];

export function TransformEditorTabs({
  activeTab,
  onChange,
}: {
  activeTab: TransformEditorTab;
  onChange: (tab: TransformEditorTab) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex overflow-x-auto border-b">
      {TRANSFORM_EDITOR_TABS.map((tab) => (
        <button
          key={tab}
          onClick={() => onChange(tab)}
          className={[
            "shrink-0 whitespace-nowrap px-4 py-2 text-sm font-medium capitalize -mb-px border-b-2 transition-colors",
            activeTab === tab
              ? "border-primary text-foreground"
              : "border-transparent text-muted-foreground hover:text-foreground",
          ].join(" ")}
          data-testid={`tab-${tab}`}
        >
          {tab === "editor"
            ? i18nT("Editor")
            : tab === "tests"
              ? i18nT("Tests")
              : tab === "versions"
                ? i18nT("Versions")
                : i18nT("Lineage")}
        </button>
      ))}
    </div>
  );
}
