import { useLayoutEffect, useRef } from "react";

import { Input } from "@/components/ui/input";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { ReviewField } from "@/modules/approvals/operationReview";

type JsonRecord = Record<string, unknown>;
type ValuePath = Array<string | number>;
type Choice = string | number | boolean;

function isRecord(value: unknown): value is JsonRecord {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function enumChoices(schema: JsonRecord | undefined): Choice[] {
  const values = schema?.enum;
  return Array.isArray(values) &&
    values.length > 0 &&
    values.every((value) =>
      ["string", "number", "boolean"].includes(typeof value),
    )
    ? (values as Choice[])
    : [];
}

function SchemaChoice({
  value,
  schema,
  label,
  disabled,
  onChange,
}: {
  value: unknown;
  schema: JsonRecord | undefined;
  label: string;
  disabled: boolean;
  onChange: (value: Choice) => void;
}) {
  const choices = enumChoices(schema);
  const selected = choices.findIndex((choice) => choice === value);
  return (
    <select
      aria-label={label}
      className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm disabled:cursor-not-allowed disabled:opacity-60"
      value={selected < 0 ? "current" : String(selected)}
      disabled={disabled}
      onChange={(event) => onChange(choices[Number(event.target.value)])}
    >
      {selected < 0 && <option value="current">{String(value ?? "")}</option>}
      {choices.map((choice, index) => (
        <option key={index} value={index}>
          {String(choice)}
        </option>
      ))}
    </select>
  );
}

function humanize(name: string): string {
  if (name === "external_system") return defineSourceText("Destination");
  const words = name
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1));
  return words.join(" ") || name;
}

function singular(label: string): string {
  if (/ies$/i.test(label)) return `${label.slice(0, -3)}y`;
  if (/s$/i.test(label) && !/ss$/i.test(label)) return label.slice(0, -1);
  return label;
}

function parseStructuredValue(text: string, original: unknown): unknown {
  try {
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === "object" ? parsed : original;
  } catch {
    return original;
  }
}

function replaceAtPath(
  current: unknown,
  path: ValuePath,
  nextValue: unknown,
): unknown {
  if (path.length === 0) return nextValue;
  const [head, ...tail] = path;
  if (Array.isArray(current) && typeof head === "number") {
    return current.map((value, index) =>
      index === head ? replaceAtPath(value, tail, nextValue) : value,
    );
  }
  if (isRecord(current) && typeof head === "string") {
    return {
      ...current,
      [head]: replaceAtPath(current[head], tail, nextValue),
    };
  }
  return current;
}

function scalarFromInput(text: string, original: unknown): unknown {
  if (typeof original === "number") {
    const number = Number(text);
    return Number.isFinite(number) ? number : original;
  }
  return text;
}

function isStructuredReviewField(field: ReviewField): boolean {
  return Boolean(field.original) && typeof field.original === "object";
}

function StructuredValue({
  value,
  path,
  schema,
  disabled,
  onChange,
}: {
  value: unknown;
  path: ValuePath;
  schema?: JsonRecord;
  disabled: boolean;
  onChange: (path: ValuePath, next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const fieldName = path.at(-1);
  const accessibleName =
    typeof fieldName === "string"
      ? humanize(fieldName)
      : i18nT("Item {value0}", { value0: Number(fieldName ?? 0) + 1 });
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return (
        <div className="text-xs text-muted-foreground">{i18nT("No items")}</div>
      );
    }
    return (
      <div className="space-y-2">
        {value.map((entry, index) => {
          const heading = isRecord(entry)
            ? ([entry.name, entry.title, entry.label].find(
                (candidate): candidate is string =>
                  typeof candidate === "string" && candidate.length > 0,
              ) ?? null)
            : null;
          return (
            <div
              key={index}
              className="space-y-2 border-l-2 border-border pl-3"
            >
              <div className="truncate text-xs font-medium text-foreground">
                {heading ?? i18nT("Item {value0}", { value0: index + 1 })}
              </div>
              <StructuredValue
                value={entry}
                path={[...path, index]}
                schema={isRecord(schema?.items) ? schema.items : undefined}
                disabled={disabled}
                onChange={onChange}
              />
            </div>
          );
        })}
      </div>
    );
  }

  if (isRecord(value)) {
    const entries = Object.entries(value);
    if (entries.length === 0) {
      return (
        <div className="text-xs text-muted-foreground">
          {i18nT("No details")}
        </div>
      );
    }
    return (
      <div className="grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
        {entries.map(([key, entry]) => (
          <div
            key={key}
            className={
              typeof entry === "object" || key === "rationale"
                ? "min-w-0 space-y-1 sm:col-span-2"
                : "min-w-0 space-y-1"
            }
          >
            <label className="text-caption font-medium text-muted-foreground">
              {isRecord(schema?.properties) &&
              isRecord(schema.properties[key]) &&
              typeof schema.properties[key].title === "string"
                ? schema.properties[key].title
                : humanize(key)}
            </label>
            <StructuredValue
              value={entry}
              path={[...path, key]}
              schema={
                isRecord(schema?.properties) && isRecord(schema.properties[key])
                  ? schema.properties[key]
                  : undefined
              }
              disabled={disabled}
              onChange={onChange}
            />
          </div>
        ))}
      </div>
    );
  }

  if (schema?.readOnly === true || schema?.readonly === true) {
    return (
      <output
        aria-label={accessibleName}
        className="block min-h-9 rounded-md border border-border bg-muted/30 px-3 py-2 text-sm"
      >
        {value == null ? "—" : String(value)}
      </output>
    );
  }

  if (enumChoices(schema).length > 0) {
    return (
      <SchemaChoice
        value={value}
        schema={schema}
        label={accessibleName}
        disabled={disabled}
        onChange={(next) => onChange(path, next)}
      />
    );
  }

  if (typeof value === "boolean") {
    return (
      <select
        aria-label={accessibleName}
        className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm disabled:cursor-not-allowed disabled:opacity-60"
        value={value ? "true" : "false"}
        disabled={disabled}
        onChange={(event) => onChange(path, event.target.value === "true")}
      >
        <option value="true">{i18nT("Yes")}</option>
        <option value="false">{i18nT("No")}</option>
      </select>
    );
  }

  const text = value == null ? "" : String(value);
  if (
    text.length > 80 ||
    text.includes("\n") ||
    fieldName === "rationale" ||
    fieldName === "description" ||
    fieldName === "notes"
  ) {
    return (
      <textarea
        aria-label={accessibleName}
        rows={3}
        className="min-h-20 w-full resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm leading-relaxed outline-none disabled:cursor-not-allowed disabled:opacity-60 dark:bg-input/30"
        value={text}
        disabled={disabled}
        onChange={(event) =>
          onChange(path, scalarFromInput(event.target.value, value))
        }
      />
    );
  }
  return (
    <Input
      aria-label={accessibleName}
      value={text}
      disabled={disabled}
      onChange={(event) =>
        onChange(path, scalarFromInput(event.target.value, value))
      }
    />
  );
}

function StructuredReviewField({
  field,
  value,
  disabled,
  onChange,
}: ReviewFieldEditorProps) {
  const { t: i18nT } = useI18n();
  const structured = parseStructuredValue(value, field.original);
  const update = (path: ValuePath, next: unknown) => {
    onChange(JSON.stringify(replaceAtPath(structured, path, next)));
  };
  return (
    <fieldset className="min-w-0 space-y-2 rounded-md border border-border/70 bg-muted/10 p-2.5">
      <legend className="px-1 text-caption font-medium text-foreground">
        {Array.isArray(structured) ? field.label : singular(field.label)}
        {field.readonly ? (
          <span className="ml-2 text-caption font-normal uppercase tracking-wide text-muted-foreground">
            {i18nT("Read-only")}
          </span>
        ) : null}
      </legend>
      <StructuredValue
        value={structured}
        path={[]}
        schema={field.schema}
        disabled={disabled}
        onChange={update}
      />
    </fieldset>
  );
}

function AutoGrowTextarea({
  id,
  value,
  disabled,
  onChange,
}: {
  id: string;
  value: string;
  disabled: boolean;
  onChange: (text: string) => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 448)}px`;
  }, [value]);
  return (
    <textarea
      ref={ref}
      id={id}
      rows={3}
      className="min-h-32 w-full resize-y overflow-y-auto rounded-md border border-input bg-transparent px-3 py-2 text-sm leading-relaxed outline-none disabled:cursor-not-allowed disabled:opacity-60 dark:bg-input/30"
      value={value}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

interface ReviewFieldEditorProps {
  field: ReviewField;
  value: string;
  disabled: boolean;
  onChange: (text: string) => void;
}

export function ReviewFieldEditor(props: ReviewFieldEditorProps) {
  const { field, value, disabled, onChange } = props;
  const { t: i18nT } = useI18n();
  if (isStructuredReviewField(field)) {
    return <StructuredReviewField {...props} />;
  }
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2">
        <label
          className="text-caption font-medium text-foreground"
          htmlFor={field.key}
        >
          {field.label}
        </label>
        {field.readonly ? (
          <span className="text-caption text-muted-foreground">
            {i18nT("Read-only")}
          </span>
        ) : null}
      </div>
      {enumChoices(field.schema).length > 0 ? (
        <SchemaChoice
          value={
            enumChoices(field.schema).find(
              (choice) => String(choice) === value,
            ) ?? value
          }
          schema={field.schema}
          label={field.label}
          disabled={disabled}
          onChange={(next) => onChange(String(next))}
        />
      ) : value.includes("\n") || value.length > 80 ? (
        <AutoGrowTextarea
          id={field.key}
          value={value}
          disabled={disabled}
          onChange={onChange}
        />
      ) : (
        <Input
          id={field.key}
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </div>
  );
}
