import {
  ShellArrowDownIcon,
  ShellArrowUpIcon,
} from "@/components/layout/ShellIcons";
import { cn } from "@/lib/utils";
import type { SortDirection, SortField } from "./api";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface SortControlProps {
  sort: SortField;
  direction: SortDirection;
  onChange: (sort: SortField, direction: SortDirection) => void;
}

const OPTIONS: { value: SortField; label: LocalizedText }[] = [
  { value: "updated_at", label: defineText("Updated") },
  { value: "created_at", label: defineText("Created") },
  { value: "name", label: defineText("Name") },
  { value: "kind", label: defineText("Type") },
  { value: "size_metric", label: defineText("Size") },
];

export function SortControl({ sort, direction, onChange }: SortControlProps) {
  const { t: i18nT } = useI18n();
  const toggleDirection = () =>
    onChange(sort, direction === "asc" ? "desc" : "asc");

  return (
    <div className="flex items-center gap-1" data-testid="workspace-sort">
      <select
        value={sort}
        onChange={(e) => onChange(e.target.value as SortField, direction)}
        data-testid="sort-field"
        aria-label={i18nT("Sort field")}
        className="bg-background text-foreground border-border focus-visible:outline-primary/70 rounded-sm border px-2 py-1 text-xs focus-visible:outline focus-visible:outline-2"
      >
        {OPTIONS.map((o) => (
          <option key={o.value} value={o.value}>
            {i18nT(o.label)}
          </option>
        ))}
      </select>
      <button
        type="button"
        onClick={toggleDirection}
        data-testid="sort-direction"
        data-direction={direction}
        title={direction === "asc" ? i18nT("Ascending") : i18nT("Descending")}
        aria-label={
          direction === "asc" ? i18nT("Ascending") : i18nT("Descending")
        }
        className={cn(
          "border-border rounded-sm border p-1.5",
          "hover:text-foreground text-muted-foreground transition-colors",
        )}
      >
        {direction === "asc" ? (
          <ShellArrowUpIcon className="h-3.5 w-3.5" />
        ) : (
          <ShellArrowDownIcon className="h-3.5 w-3.5" />
        )}
      </button>
    </div>
  );
}
