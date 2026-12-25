import { useI18n } from "@/lib/i18n";
import type { RelationshipMappingDraft } from "./mappingDraftRelationships";

// The select value meaning "this bound is a date the mapping declares".
const FIXED_DATE = "__fixed_date__";
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

const BOUNDS = [
  { edge: "from", columnKey: "valid_from_column", dateKey: "valid_from_date" },
  { edge: "to", columnKey: "valid_to_column", dateKey: "valid_to_date" },
] as const;

/** A bound is fixed once "Fixed date" is chosen, even before a date is typed. */
function isFixed(value: string | null | undefined): value is string {
  return value !== null && value !== undefined;
}

export function RelationshipDateFields({
  entry,
  columns,
  disabled,
  onChange,
}: {
  entry: RelationshipMappingDraft;
  columns: string[];
  disabled: boolean;
  onChange: (patch: Partial<RelationshipMappingDraft>) => void;
}) {
  const { t } = useI18n();
  const undated = entry.valid_time_mode === "undated";
  return (
    <fieldset className="space-y-2 border-t pt-2">
      <legend className="text-xs">{t("Relationship dates")}</legend>
      <label className="flex items-center gap-2 text-xs">
        <input
          type="checkbox"
          checked={undated}
          disabled={disabled}
          onChange={(event) =>
            onChange(
              event.target.checked
                ? {
                    valid_time_mode: "undated",
                    valid_from_column: null,
                    valid_to_column: null,
                    valid_from_date: null,
                    valid_to_date: null,
                  }
                : { valid_time_mode: "auto" },
            )
          }
        />
        {t("Dates are unknown")}
      </label>
      {!undated && (
        <div className="grid grid-cols-2 gap-2">
          {BOUNDS.map(({ edge, columnKey, dateKey }) => {
            const from = edge === "from";
            const fixedDate = entry[dateKey];
            const fixed = isFixed(fixedDate);
            return (
              <div key={columnKey} className="min-w-0 space-y-1 text-xs">
                <label className="block space-y-1">
                  <span>{from ? t("Valid from") : t("Valid until")}</span>
                  <select
                    value={fixed ? FIXED_DATE : (entry[columnKey] ?? "")}
                    disabled={disabled}
                    onChange={(event) => {
                      const value = event.target.value;
                      // A bound reads a column or a fixed date, never both.
                      onChange(
                        value === FIXED_DATE
                          ? { [columnKey]: null, [dateKey]: "" }
                          : { [columnKey]: value || null, [dateKey]: null },
                      );
                    }}
                    className="h-8 w-full min-w-0 rounded border bg-background px-2"
                  >
                    <option value="">{t("No explicit bound")}</option>
                    <option value={FIXED_DATE}>{t("Fixed date")}</option>
                    {columns.map((column) => (
                      <option key={column} value={column}>
                        {column}
                      </option>
                    ))}
                  </select>
                </label>
                {fixed && (
                  <input
                    // A date an agent wrote as a datetime or year stays
                    // editable as text instead of being cleared by the picker.
                    type={fixedDate === "" || ISO_DATE.test(fixedDate) ? "date" : "text"}
                    aria-label={
                      from ? t("Valid from fixed date") : t("Valid until fixed date")
                    }
                    value={fixedDate}
                    disabled={disabled}
                    onChange={(event) => onChange({ [dateKey]: event.target.value })}
                    className="h-8 w-full min-w-0 rounded border bg-background px-2"
                  />
                )}
              </div>
            );
          })}
        </div>
      )}
      {!undated && BOUNDS.some(({ dateKey }) => isFixed(entry[dateKey])) && (
        <p className="text-xs text-muted-foreground">
          {t("A fixed date applies to every relationship this mapping creates.")}
        </p>
      )}
    </fieldset>
  );
}
