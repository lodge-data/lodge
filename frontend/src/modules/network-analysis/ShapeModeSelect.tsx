import type { ShapeMode } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface ShapeModeSelectProps {
  value: ShapeMode;
  onChange: (mode: ShapeMode) => void;
  /** Label for the entity_type option. "Type" for entity graphs,
   *  "Category" for user-uploaded mappings. */
  typeLabel?: string;
}

export function ShapeModeSelect({
  value,
  onChange,
  typeLabel = defineSourceText("Type"),
}: ShapeModeSelectProps) {
  const { t: i18nT } = useI18n();
  return (
    <label className="flex items-center gap-1 text-xs text-muted-foreground">
      <span className="sr-only">{i18nT("Shape mode")}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value as ShapeMode)}
        aria-label={i18nT("Node shape mode")}
        title={i18nT("Node shape mode")}
        className="rounded border border-border bg-background px-1.5 py-0.5 text-xs"
      >
        <option value="none">{i18nT("None")}</option>
        <option value="entity_type">{typeLabel}</option>
      </select>
    </label>
  );
}
