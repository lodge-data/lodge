import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";

export function StructuredValueEditor({
  value,
  onChange,
  depth = 0,
}: {
  value: unknown;
  onChange: (value: unknown) => void;
  depth?: number;
}) {
  const { t: i18nT } = useI18n();

  if (Array.isArray(value)) {
    return (
      <div className="space-y-2 rounded border border-border p-2">
        {value.map((item, index) => (
          <div key={index} className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <StructuredValueEditor
                value={item}
                depth={depth + 1}
                onChange={(nextItem) => {
                  const next = [...value];
                  next[index] = nextItem;
                  onChange(next);
                }}
              />
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() =>
                onChange(value.filter((_, itemIndex) => itemIndex !== index))
              }
            >
              {i18nT("Remove")}
            </Button>
          </div>
        ))}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => onChange([...value, ""])}
        >
          {i18nT("Add item")}
        </Button>
      </div>
    );
  }

  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    return (
      <div className="space-y-2 rounded border border-border p-2">
        {entries.map(([key, item], index) => (
          <div
            key={`${key}:${index}`}
            className="grid gap-2 border-b border-border/70 pb-2 last:border-b-0 last:pb-0 sm:grid-cols-[9rem_minmax(0,1fr)_auto]"
          >
            <Input
              value={key}
              aria-label={i18nT("Field name")}
              onChange={(event) => {
                const nextKey = event.target.value;
                const nextEntries = [...entries];
                nextEntries[index] = [nextKey, item];
                onChange(Object.fromEntries(nextEntries));
              }}
            />
            <StructuredValueEditor
              value={item}
              depth={depth + 1}
              onChange={(nextItem) => {
                const nextEntries = [...entries];
                nextEntries[index] = [key, nextItem];
                onChange(Object.fromEntries(nextEntries));
              }}
            />
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() =>
                onChange(
                  Object.fromEntries(
                    entries.filter((_, itemIndex) => itemIndex !== index),
                  ),
                )
              }
            >
              {i18nT("Remove")}
            </Button>
          </div>
        ))}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            let suffix = entries.length + 1;
            let key = `field_${suffix}`;
            const existing = new Set(entries.map(([name]) => name));
            while (existing.has(key)) key = `field_${++suffix}`;
            onChange({ ...(value as Record<string, unknown>), [key]: "" });
          }}
        >
          {i18nT("Add field")}
        </Button>
      </div>
    );
  }

  if (typeof value === "boolean") {
    return (
      <select
        value={String(value)}
        onChange={(event) => onChange(event.target.value === "true")}
        className="h-9 w-full rounded border border-border bg-background px-2 text-sm"
        aria-label={i18nT("Boolean value")}
      >
        <option value="true">{i18nT("True")}</option>
        <option value="false">{i18nT("False")}</option>
      </select>
    );
  }

  if (typeof value === "number") {
    return (
      <Input
        type="number"
        step="any"
        value={Number.isFinite(value) ? String(value) : ""}
        aria-label={i18nT("Numeric value")}
        onChange={(event) => {
          const parsed = Number(event.target.value);
          if (Number.isFinite(parsed)) onChange(parsed);
        }}
      />
    );
  }

  return (
    <textarea
      value={value == null ? "" : String(value)}
      onChange={(event) => onChange(event.target.value)}
      rows={depth === 0 ? 4 : 2}
      aria-label={i18nT("Text value")}
      className="min-h-9 w-full resize-y rounded border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    />
  );
}
