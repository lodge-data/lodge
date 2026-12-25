import { useCallback, useMemo, useState } from "react";
import { CONNECTOR_SECRET_MARKER } from "@/api/types";
import { isDataTableIdReferenceField } from "../schemaFieldKinds";
import {
  DataTableColumnField,
  DataTableIdField,
  QueryTemplateField,
} from "./DataTableFields";
import { isColumnNameField } from "./datatableUtils";
import {
  isEmptyFormValue,
  isRenderableField,
  isWideField,
  titleFor,
} from "./schemaUtils";
import type { FieldRendererProps } from "./types";
import { useI18n } from "@/lib/i18n";
import {
  triggerBinding,
  triggerBindingLabel,
  triggerBindingPath,
} from "@/modules/pipelines/inspectors/inspectorConfigFields";
import { TriggerBindableControl } from "@/modules/pipelines/inspectors/TriggerBinding";

function StringField(props: FieldRendererProps) {
  const { t: i18nT } = useI18n();
  const {
    fieldName,
    schema,
    value,
    onChange,
    fieldId,
    formValue,
    datatableOptions,
    datatablesLoading,
  } = props;
  const isSecret = schema[CONNECTOR_SECRET_MARKER] === true;
  const inputType = isSecret
    ? "password"
    : schema.format === "password"
      ? "password"
      : schema.format === "email"
        ? "email"
        : schema.format === "date"
          ? "date"
          : schema.format === "uri"
            ? "url"
            : "text";

  if (isDataTableIdReferenceField(fieldName, schema)) {
    return (
      <DataTableIdField
        value={value}
        onChange={onChange}
        fieldId={fieldId}
        datatableOptions={datatableOptions}
        datatablesLoading={datatablesLoading}
      />
    );
  }

  if (isColumnNameField(fieldName, schema) && datatableOptions.length > 0) {
    return (
      <DataTableColumnField
        fieldName={fieldName}
        value={value}
        onChange={onChange}
        fieldId={fieldId}
        formValue={formValue}
        datatableOptions={datatableOptions}
      />
    );
  }

  if (fieldName === "query_template" && schema.format === "textarea") {
    return (
      <QueryTemplateField
        value={value}
        onChange={onChange}
        fieldId={fieldId}
        formValue={formValue}
        datatableOptions={datatableOptions}
      />
    );
  }

  if (schema.enum && schema.enum.length > 0) {
    return (
      <select
        id={fieldId}
        value={(value as string | undefined) ?? ""}
        onChange={(e) => onChange(e.target.value)}
        className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
      >
        <option value="">{i18nT("— select —")}</option>
        {schema.enum.map((opt) => (
          <option key={opt} value={opt}>
            {opt}
          </option>
        ))}
      </select>
    );
  }

  if (schema.format === "textarea") {
    return (
      <textarea
        id={fieldId}
        value={(value as string | undefined) ?? ""}
        onChange={(e) => onChange(e.target.value)}
        rows={6}
        className="min-h-32 w-full resize-y rounded border border-border bg-background px-3 py-2 font-mono text-sm"
      />
    );
  }

  return (
    <input
      id={fieldId}
      type={inputType}
      value={(value as string | undefined) ?? ""}
      onChange={(e) => onChange(e.target.value)}
      autoComplete={isSecret ? "new-password" : undefined}
      className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
    />
  );
}

function NumberField({ schema, value, onChange, fieldId }: FieldRendererProps) {
  return (
    <input
      id={fieldId}
      type="number"
      value={(value as number | undefined) ?? ""}
      min={schema.minimum}
      max={schema.maximum}
      step={schema.type === "integer" ? 1 : "any"}
      onChange={(e) => {
        const raw = e.target.value;
        if (raw === "") {
          onChange(undefined);
          return;
        }
        const parsed =
          schema.type === "integer" ? parseInt(raw, 10) : parseFloat(raw);
        onChange(Number.isNaN(parsed) ? undefined : parsed);
      }}
      className="w-full rounded border border-border bg-background px-3 py-2 text-sm"
    />
  );
}

function BooleanField({
  schema,
  value,
  onChange,
  fieldId,
}: FieldRendererProps) {
  const checked =
    (value as boolean | undefined) ??
    (typeof schema.default === "boolean" ? schema.default : false);
  return (
    <input
      id={fieldId}
      type="checkbox"
      checked={checked}
      onChange={(e) => onChange(e.target.checked)}
      className="h-4 w-4 rounded border-border"
    />
  );
}

function ArrayStringField({ value, onChange, fieldId }: FieldRendererProps) {
  const { t: i18nT } = useI18n();
  const items = useMemo(
    () => (Array.isArray(value) ? (value as string[]) : []),
    [value],
  );
  const [draft, setDraft] = useState("");

  const commit = useCallback(
    (raw: string) => {
      const trimmed = raw.trim();
      if (!trimmed) return;
      if (items.includes(trimmed)) {
        setDraft("");
        return;
      }
      onChange([...items, trimmed]);
      setDraft("");
    },
    [items, onChange],
  );

  const removeAt = useCallback(
    (idx: number) => {
      const next = items.slice();
      next.splice(idx, 1);
      onChange(next);
    },
    [items, onChange],
  );

  return (
    <div className="rounded border border-border bg-background p-2">
      {items.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1">
          {items.map((item, idx) => {
            // An item bound to the trigger's payload is read at run time;
            // it is listed by the field it reads.
            const bound = triggerBindingPath(item);
            const label =
              bound === null ? item : triggerBindingLabel(bound, i18nT);
            return (
              <span
                key={`${label}-${idx}`}
                className="inline-flex items-center gap-1 rounded bg-muted px-2 py-0.5 text-xs"
              >
                {label}
                <button
                  type="button"
                  onClick={() => removeAt(idx)}
                  className="text-muted-foreground hover:text-destructive"
                  aria-label={i18nT("Remove {value0}", { value0: label })}
                >
                  ×
                </button>
              </span>
            );
          })}
        </div>
      )}
      <input
        id={fieldId}
        type="text"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === ",") {
            e.preventDefault();
            commit(draft);
          } else if (
            e.key === "Backspace" &&
            draft === "" &&
            items.length > 0
          ) {
            removeAt(items.length - 1);
          }
        }}
        onBlur={() => commit(draft)}
        placeholder={i18nT("Type and press Enter")}
        className="w-full bg-transparent text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
      />
    </div>
  );
}

function ArrayEnumField({
  schema,
  value,
  onChange,
  fieldId,
}: FieldRendererProps) {
  const { t: i18nT } = useI18n();
  const options = schema.items?.enum ?? [];
  const selected = useMemo(
    () =>
      Array.isArray(value)
        ? (value.filter((item) => typeof item === "string") as string[])
        : [],
    [value],
  );
  // Items bound to the trigger's payload are read at run time. They stay in
  // the list as options are toggled and are shown by the field they read.
  const boundPaths = useMemo(
    () =>
      Array.isArray(value)
        ? value
            .map((item) => triggerBindingPath(item))
            .filter((path): path is string => path !== null)
        : [],
    [value],
  );
  const selectedSet = useMemo(() => new Set(selected), [selected]);
  const count = selected.length + boundPaths.length;

  const toggle = useCallback(
    (option: string) => {
      const options = selectedSet.has(option)
        ? selected.filter((item) => item !== option)
        : [...selected, option];
      onChange([...boundPaths.map(triggerBinding), ...options]);
    },
    [boundPaths, onChange, selected, selectedSet],
  );

  return (
    <div className="rounded border border-border bg-background p-2">
      <div className="mb-2 flex items-center justify-between gap-2 text-caption text-muted-foreground">
        <span>
          {count > 0
            ? i18nT("{value0} selected", { value0: count })
            : i18nT("Using connector default")}
        </span>
        {count > 0 && (
          <button
            type="button"
            onClick={() => onChange([])}
            className="text-primary hover:underline"
          >
            {i18nT("Clear")}
          </button>
        )}
      </div>
      {boundPaths.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1">
          {boundPaths.map((path, idx) => (
            <span
              key={`${path}-${idx}`}
              className="inline-flex items-center rounded bg-muted px-2 py-0.5 text-xs"
            >
              {triggerBindingLabel(path, i18nT)}
            </span>
          ))}
        </div>
      )}
      <div className="grid max-h-56 grid-cols-1 gap-1 overflow-y-auto pr-1 sm:grid-cols-2">
        {options.map((option) => {
          const optionId = `${fieldId}-${option.replace(/[^A-Za-z0-9_-]/g, "_")}`;
          return (
            <label
              key={option}
              htmlFor={optionId}
              className="flex min-w-0 items-center gap-2 rounded border border-transparent px-2 py-1 text-xs hover:border-border hover:bg-surface-hover"
            >
              <input
                id={optionId}
                type="checkbox"
                checked={selectedSet.has(option)}
                onChange={() => toggle(option)}
                className="h-3.5 w-3.5 shrink-0 rounded border-border"
              />
              <span className="min-w-0 truncate font-mono">{option}</span>
            </label>
          );
        })}
      </div>
    </div>
  );
}

function NestedObjectField({
  schema,
  value,
  onChange,
  fieldId,
}: FieldRendererProps) {
  const properties = schema.properties ?? {};
  const obj = useMemo(
    () => (value as Record<string, unknown> | undefined) ?? {},
    [value],
  );

  const handleSubChange = useCallback(
    (subKey: string, subValue: unknown) => {
      const next = { ...obj };
      if (isEmptyFormValue(subValue)) {
        delete next[subKey];
      } else {
        next[subKey] = subValue;
      }
      onChange(next);
    },
    [obj, onChange],
  );

  const subEntries = Object.entries(properties);
  const useGrid = subEntries.length >= 3;
  const containerClass = useGrid
    ? "grid grid-cols-1 gap-x-3 gap-y-2 rounded-lg border border-border bg-surface-raised p-3 sm:grid-cols-2"
    : "space-y-2 rounded-lg border border-border bg-surface-raised p-3";

  return (
    <div className={containerClass}>
      {subEntries.map(([subKey, subSchema]) => {
        if (!isRenderableField(subSchema)) {
          return (
            <UnsupportedSchemaWarning
              key={subKey}
              fieldName={`${fieldId}.${subKey}`}
            />
          );
        }
        const subId = `${fieldId}.${subKey}`;
        const subTitle = titleFor(subKey, subSchema);
        const wide = useGrid && isWideField(subSchema);
        return (
          <div
            key={subKey}
            className={`space-y-1 ${wide ? "sm:col-span-2" : ""}`}
          >
            <label
              htmlFor={subId}
              className="block text-xs font-medium text-foreground"
            >
              {subTitle}
            </label>
            <LeafField
              fieldName={subKey}
              schema={subSchema}
              value={obj[subKey]}
              onChange={(next) => handleSubChange(subKey, next)}
              isRequired={false}
              fieldId={subId}
              formValue={obj}
              datatableOptions={[]}
              datatablesLoading={false}
            />
            {subSchema.description && (
              <p className="text-caption text-muted-foreground">
                {subSchema.description}
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}

/**
 * One setting. In a pipeline step with a webhook trigger, any setting can be
 * saved as a binding to the payload that starts the run
 * (``{"$trigger": "<field>"}``): it shows which field it reads, and choosing a
 * fixed value brings back its own control. Outside such a step, and for a
 * setting with no binding, only the setting's own control shows.
 */
export function LeafField(props: FieldRendererProps) {
  return (
    <TriggerBindableControl
      bindable
      label={titleFor(props.fieldName, props.schema)}
      value={props.value}
      onChange={props.onChange}
      fixed={(value, onChange) => (
        <FixedLeafField {...props} value={value} onChange={onChange} />
      )}
    />
  );
}

function FixedLeafField(props: FieldRendererProps) {
  const { schema } = props;
  if (schema.type === "string") return <StringField {...props} />;
  if (schema.type === "integer" || schema.type === "number") {
    return <NumberField {...props} />;
  }
  if (schema.type === "boolean") return <BooleanField {...props} />;
  if (schema.type === "array" && schema.items?.enum?.length) {
    return <ArrayEnumField {...props} />;
  }
  if (schema.type === "array") return <ArrayStringField {...props} />;
  if (schema.type === "object") return <NestedObjectField {...props} />;
  return <UnsupportedSchemaWarning fieldName={props.fieldId} />;
}

export function UnsupportedSchemaWarning({ fieldName }: { fieldName: string }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
      {i18nT("Field")}
      <code>{fieldName}</code>{" "}
      {i18nT(
        "uses a JSON Schema feature this UI cannot render. Report this to the connector author — the backend ConfigSpec must use the documented subset.",
      )}
    </div>
  );
}
