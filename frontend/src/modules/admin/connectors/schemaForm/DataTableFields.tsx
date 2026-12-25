import { useState } from "react";
import type { SchemaFormValue } from "@/api/types";
import { isUserSelectableColumnName } from "@/modules/tables/selectableColumns";
import type { SchemaFormDataTableOption } from "./types";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

function datatableFieldForColumn(
  fieldName: string,
  formValue: SchemaFormValue,
): string | null {
  const candidates = [];
  if (fieldName.endsWith("_column")) {
    candidates.push(`${fieldName.slice(0, -"_column".length)}_datatable_id`);
  }
  candidates.push("seed_datatable_id", "datatable_id", "source_datatable_id");
  return (
    candidates.find((candidate) => typeof formValue[candidate] === "string") ??
    null
  );
}

export function QueryTemplateField({
  value,
  onChange,
  fieldId,
  formValue,
  datatableOptions,
}: {
  value: unknown;
  onChange: (next: unknown) => void;
  fieldId: string;
  formValue: SchemaFormValue;
  datatableOptions: SchemaFormDataTableOption[];
}) {
  const { t: i18nT } = useI18n();
  const current = typeof value === "string" ? value : "";
  const datatableId =
    typeof formValue.seed_datatable_id === "string"
      ? formValue.seed_datatable_id
      : "";
  const selectedTable =
    datatableOptions.find((option) => option.id === datatableId) ?? null;
  const selectableColumns =
    selectedTable?.columns.filter((column) =>
      isUserSelectableColumnName(column.name),
    ) ?? [];

  const appendColumn = (columnName: string) => {
    const token = `{${columnName}}`;
    const separator =
      current.trim().length > 0 && !current.endsWith(" ") ? " " : "";
    onChange(`${current}${separator}${token}`);
  };

  return (
    <div className="space-y-2">
      <textarea
        id={fieldId}
        value={current}
        onChange={(e) => onChange(e.target.value)}
        rows={4}
        placeholder={i18nT("'{'full_name'}' '{'company'}' LinkedIn")}
        className="min-h-24 w-full resize-y rounded border border-border bg-background px-3 py-2 font-mono text-sm"
      />
      <div className="rounded-lg border border-dashed border-border bg-surface-raised px-3 py-2">
        <div className="mb-1 text-caption font-medium text-muted-foreground">
          {i18nT("Insert columns")}
        </div>
        {selectedTable ? (
          <div className="flex max-h-28 flex-wrap gap-1 overflow-y-auto">
            {selectableColumns.map((column) => (
              <button
                key={column.name}
                type="button"
                onClick={() => appendColumn(column.name)}
                className="rounded border border-border bg-background px-1.5 py-0.5 font-mono text-caption text-foreground hover:bg-surface-hover"
              >
                {i18nT("'{'{value0}'}'", { value0: column.name })}
              </button>
            ))}
          </div>
        ) : (
          <div className="text-caption text-muted-foreground">
            {i18nT("Select a seed DataTable to insert column variables.")}
          </div>
        )}
      </div>
    </div>
  );
}

export function DataTableIdField({
  value,
  onChange,
  fieldId,
  datatableOptions,
  datatablesLoading,
}: {
  value: unknown;
  onChange: (next: unknown) => void;
  fieldId: string;
  datatableOptions: SchemaFormDataTableOption[];
  datatablesLoading: boolean;
}) {
  const { t: i18nT } = useI18n();
  const current = typeof value === "string" ? value : "";
  const matchesOption = datatableOptions.some(
    (option) => option.id === current,
  );
  const [manual, setManual] = useState(current !== "" && !matchesOption);
  const effectiveManual = manual && current !== "" && !matchesOption;
  const selectValue = effectiveManual ? "__manual__" : current;
  return (
    <div className="space-y-2">
      <select
        id={fieldId}
        value={selectValue}
        onChange={(e) => {
          if (e.target.value === "__manual__") {
            setManual(true);
            return;
          }
          setManual(false);
          onChange(e.target.value);
        }}
        className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
      >
        <option value="">
          {datatablesLoading
            ? i18nT("Loading DataTables...")
            : i18nT("Select DataTable...")}
        </option>
        {datatableOptions.map((option) => (
          <option key={option.id} value={option.id}>
            {option.displayName}
            {typeof option.rowCount === "number"
              ? i18nT("({value0} rows)", {
                  value0: option.rowCount.toLocaleString(getActiveLocale()),
                })
              : ""}
          </option>
        ))}
        <option value="__manual__">{i18nT("Manual DataTable ID...")}</option>
      </select>
      {effectiveManual && (
        <input
          id={`${fieldId}-manual`}
          type="text"
          value={current}
          onChange={(e) => onChange(e.target.value)}
          placeholder={i18nT("Paste a DataTable UUID")}
          className="w-full rounded border border-border bg-background px-3 py-2 font-mono text-sm"
        />
      )}
    </div>
  );
}

export function DataTableColumnField({
  fieldName,
  value,
  onChange,
  fieldId,
  formValue,
  datatableOptions,
}: {
  fieldName: string;
  value: unknown;
  onChange: (next: unknown) => void;
  fieldId: string;
  formValue: SchemaFormValue;
  datatableOptions: SchemaFormDataTableOption[];
}) {
  const { t: i18nT } = useI18n();
  const current = typeof value === "string" ? value : "";
  const datatableField = datatableFieldForColumn(fieldName, formValue);
  const datatableId =
    datatableField && typeof formValue[datatableField] === "string"
      ? (formValue[datatableField] as string)
      : "";
  const selectedTable =
    datatableOptions.find((option) => option.id === datatableId) ?? null;
  const selectableColumns =
    selectedTable?.columns.filter((column) =>
      isUserSelectableColumnName(column.name),
    ) ?? [];
  const matchesColumn =
    selectableColumns.some((column) => column.name === current) ?? false;
  const [manual, setManual] = useState(current !== "" && !matchesColumn);

  if (!selectedTable) {
    return (
      <input
        id={fieldId}
        type="text"
        value={current}
        onChange={(e) => onChange(e.target.value)}
        placeholder={i18nT("Select a DataTable first, or type a column")}
        className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
      />
    );
  }

  const effectiveManual = manual && current !== "" && !matchesColumn;
  const selectValue = effectiveManual ? "__manual__" : current;
  return (
    <div className="space-y-2">
      <select
        id={fieldId}
        value={selectValue}
        onChange={(e) => {
          if (e.target.value === "__manual__") {
            setManual(true);
            return;
          }
          setManual(false);
          onChange(e.target.value);
        }}
        className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
      >
        <option value="">{i18nT("Select column...")}</option>
        {selectableColumns.map((column) => (
          <option key={column.name} value={column.name}>
            {column.name}
            {column.type ? i18nT("({value0})", { value0: column.type }) : ""}
          </option>
        ))}
        <option value="__manual__">{i18nT("Manual column...")}</option>
      </select>
      {effectiveManual && (
        <input
          id={`${fieldId}-manual`}
          type="text"
          value={current}
          onChange={(e) => onChange(e.target.value)}
          placeholder={i18nT("Column name")}
          className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
        />
      )}
    </div>
  );
}
