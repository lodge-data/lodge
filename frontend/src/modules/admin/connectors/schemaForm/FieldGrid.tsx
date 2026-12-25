import type { ReactNode } from "react";
import type { SchemaFormValue } from "@/api/types";
import { LeafField, UnsupportedSchemaWarning } from "./FieldRenderers";
import { isRenderableField, isWideField, titleFor } from "./schemaUtils";
import type { PropertyEntry, SchemaFormDataTableOption } from "./types";
import { useI18n } from "@/lib/i18n";

interface SchemaFieldProps {
  entry: PropertyEntry;
  value: SchemaFormValue;
  onChange: (key: string, next: unknown) => void;
  errors: Record<string, string>;
  required: Set<string>;
  idPrefix: string;
  useGrid: boolean;
  hideLabel?: boolean;
  datatableOptions: SchemaFormDataTableOption[];
  datatablesLoading: boolean;
}

const EXTRACTION_FIELDS = new Set([
  "extraction_schema",
  "extraction_records_field",
  "extraction_prompt",
  "extraction_key_columns",
  "self_hosted_native_extraction_enabled",
]);

function SchemaField({
  entry,
  value,
  onChange,
  errors,
  required,
  idPrefix,
  useGrid,
  hideLabel = false,
  datatableOptions,
  datatablesLoading,
}: SchemaFieldProps) {
  const { t: i18nT } = useI18n();
  const [key, fieldSchema] = entry;
  if (shouldHideField(key, value)) return null;
  if (!isRenderableField(fieldSchema)) {
    return (
      <UnsupportedSchemaWarning key={key} fieldName={`${idPrefix}.${key}`} />
    );
  }
  const fieldId = `${idPrefix}-${key}`;
  const fieldError = errors[key];
  const isRequired = required.has(key);
  const title = titleFor(key, fieldSchema);
  const wide = useGrid && isWideField(fieldSchema);
  return (
    <div key={key} className={`space-y-1 ${wide ? "sm:col-span-2" : ""}`}>
      <label
        htmlFor={fieldId}
        className={
          hideLabel ? "sr-only" : "block text-xs font-medium text-foreground"
        }
      >
        {title}
        {isRequired && (
          <span
            className="ml-1 text-destructive"
            aria-label={i18nT("required")}
          >
            *
          </span>
        )}
      </label>
      <LeafField
        fieldName={key}
        schema={fieldSchema}
        value={value[key]}
        onChange={(next) => onChange(key, next)}
        isRequired={isRequired}
        error={fieldError}
        fieldId={fieldId}
        formValue={value}
        datatableOptions={datatableOptions}
        datatablesLoading={datatablesLoading}
      />
      {fieldSchema.description && (
        <p id={`${fieldId}-desc`} className="text-caption text-muted-foreground">
          {fieldSchema.description}
        </p>
      )}
      {fieldError && (
        <p
          id={`${fieldId}-error`}
          className="text-caption text-destructive"
          role="alert"
        >
          {fieldError}
        </p>
      )}
    </div>
  );
}

function shouldHideField(key: string, value: SchemaFormValue): boolean {
  if (EXTRACTION_FIELDS.has(key)) {
    return value.operation !== "extract";
  }
  if (key === "formats" && value.operation === "extract") {
    return true;
  }
  if (key === "query_template") {
    return value.operation !== "search";
  }
  if (key === "seed_column") {
    return (
      value.operation === "search" &&
      typeof value.query_template === "string" &&
      value.query_template.trim().length > 0
    );
  }
  return false;
}

interface FieldGridProps {
  entries: PropertyEntry[];
  value: SchemaFormValue;
  onChange: (key: string, next: unknown) => void;
  errors: Record<string, string>;
  required: Set<string>;
  idPrefix: string;
  hideLabels?: boolean;
  datatableOptions: SchemaFormDataTableOption[];
  datatablesLoading: boolean;
}

export function FieldGrid({
  entries,
  value,
  onChange,
  errors,
  required,
  idPrefix,
  hideLabels = false,
  datatableOptions,
  datatablesLoading,
}: FieldGridProps) {
  const useGrid = entries.length >= 3;
  const containerClass = useGrid
    ? "grid grid-cols-1 gap-x-3 gap-y-3 sm:grid-cols-2"
    : "space-y-3";
  return (
    <div className={containerClass}>
      {entries.map((entry) => (
        <SchemaField
          key={entry[0]}
          entry={entry}
          value={value}
          onChange={onChange}
          errors={errors}
          required={required}
          idPrefix={idPrefix}
          useGrid={useGrid}
          hideLabel={hideLabels}
          datatableOptions={datatableOptions}
          datatablesLoading={datatablesLoading}
        />
      ))}
    </div>
  );
}

export function FormSection({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="space-y-2 border-t border-border pt-3 first:border-t-0 first:pt-0">
      <h5 className="text-xs font-semibold text-foreground">{title}</h5>
      {children}
    </section>
  );
}
