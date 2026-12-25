import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { RowFilterDraft } from "./mappingDraft";

export function RowFilterEditor({
  sourceColumns,
  entries,
  onChange,
  disabled,
}: {
  sourceColumns: string[];
  entries: RowFilterDraft[];
  onChange: (next: RowFilterDraft[]) => void;
  disabled?: boolean;
}) {
  const { t: i18nT } = useI18n();
  function update(index: number, patch: Partial<RowFilterDraft>) {
    onChange(
      entries.map((entry, i) => (i === index ? { ...entry, ...patch } : entry)),
    );
  }
  return (
    <div className="space-y-2 rounded border border-border bg-background px-2 py-2 text-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="space-y-0.5">
          <span className="font-medium">{i18nT("Only use some rows")}</span>
          <span className="block text-muted-foreground">
            {i18nT(
              "Keep only rows where a column equals a value. Use this when one table holds several rows per identity and date, such as an offense line and a defense line.",
            )}
          </span>
        </span>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 shrink-0 text-xs"
          onClick={() => onChange([...entries, { column: "", value: "" }])}
          disabled={disabled || sourceColumns.length === 0}
        >
          {i18nT("Add condition")}
        </Button>
      </div>
      {entries.map((entry, index) => (
        <div key={index} className="flex items-center gap-2">
          <select
            value={entry.column}
            onChange={(event) => update(index, { column: event.target.value })}
            className="h-8 min-w-0 flex-1 rounded border border-border bg-background px-2 font-mono text-xs"
            disabled={disabled}
            aria-label={i18nT("Filter column")}
          >
            <option value="">{i18nT("Choose a column")}</option>
            {sourceColumns.map((column) => (
              <option key={column} value={column}>
                {column}
              </option>
            ))}
          </select>
          <span className="text-muted-foreground">=</span>
          <input
            value={entry.value}
            onChange={(event) => update(index, { value: event.target.value })}
            placeholder={i18nT("value")}
            className="h-8 min-w-0 flex-1 rounded border border-border bg-background px-2 font-mono text-xs"
            disabled={disabled}
            aria-label={i18nT("Filter value")}
          />
          <Button
            variant="ghost"
            size="sm"
            className="h-8 shrink-0 text-xs text-destructive hover:text-destructive"
            onClick={() => onChange(entries.filter((_, i) => i !== index))}
            disabled={disabled}
          >
            {i18nT("Remove")}
          </Button>
        </div>
      ))}
    </div>
  );
}
