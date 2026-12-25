import { useId } from "react";

import type { ConnectorFieldSchema, ConnectorSchema } from "@/api/types";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import { ConnectorWriteTarget } from "@/modules/connections/ConnectorWriteTarget";
import { ConfigPickerControl } from "./ConfigPickerControl";
import { isPlainFieldGroup, triggerBindingPath } from "./inspectorConfigFields";
import { TriggerBindableControl } from "./TriggerBinding";
import { useI18n } from "@/lib/i18n";

/**
 * Polished field renderer for the inspector config editor. Deliberately not the
 * shared admin SchemaForm — this surface needs a product-grade look (segmented
 * enums, real toggles, clean inputs) rather than raw selects.
 */
const WRITE_TARGET_KEYS = new Set(["connector_type", "connector_id", "record_type", "operation"]);

export function InspectorConfigFields({
  schema,
  value,
  onChange,
  projectId,
}: {
  schema: ConnectorSchema;
  value: Record<string, unknown>;
  onChange: (key: string, next: unknown) => void;
  projectId?: string;
}) {
  // A provider write target is four linked choices (connection, its app,
  // record type, operation), so it renders as one control, not four fields.
  const writeTarget =
    projectId !== undefined &&
    schema.properties?.connector_id?.["x-lodge-picker"] === "writable_connection";
  const entries = Object.entries(schema.properties ?? {}).filter(
    ([key, field]) =>
      (!writeTarget || !WRITE_TARGET_KEYS.has(key)) && visibleFor(field, value, schema),
  );
  const required = new Set(schema.required ?? []);
  return (
    <div className="space-y-4">
      {writeTarget ? (
        <ConnectorWriteTarget projectId={projectId} config={value} setConfig={onChange} />
      ) : null}
      {entries.map(([key, field]) => (
        <ConfigField
          key={key}
          name={key}
          field={field}
          required={required.has(key)}
          value={value[key]}
          onChange={(next) => onChange(key, next)}
          projectId={projectId}
          formValue={value}
        />
      ))}
    </div>
  );
}

function ConfigField({
  name,
  field,
  required,
  value,
  onChange,
  projectId,
  formValue,
}: {
  name: string;
  field: ConnectorFieldSchema;
  required: boolean;
  value: unknown;
  onChange: (next: unknown) => void;
  projectId?: string;
  formValue?: Record<string, unknown>;
}) {
  const { t: i18nT } = useI18n();
  const inputId = useId();
  const title = field.title || humanize(name);
  const effective = value ?? field.default;

  const picker = field["x-lodge-picker"] && projectId ? field["x-lodge-picker"] : null;
  // A plain setting saved as a trigger binding still shows that binding;
  // choosing "Fixed value" clears it and the setting's own control returns.
  const bound = triggerBindingPath(value) !== null;
  const bindable = bound || field["x-lodge-trigger-bindable"] === true;
  if (picker || bound) {
    return (
      <div className="space-y-1.5">
        <FieldLabel title={title} required={required} />
        <TriggerBindableControl
          bindable={bindable}
          label={title}
          value={value}
          onChange={onChange}
          fixed={(fixedValue, setFixed) =>
            picker && projectId ? (
              <ConfigPickerControl
                picker={picker}
                field={field}
                title={title}
                projectId={projectId}
                value={fixedValue}
                onChange={setFixed}
                formValue={formValue ?? {}}
              />
            ) : null
          }
        />
        {field.description ? <FieldHint text={field.description} /> : null}
      </div>
    );
  }

  if (field.type === "object" && isPlainFieldGroup(field)) {
    const group =
      value && typeof value === "object" && !Array.isArray(value)
        ? (value as Record<string, unknown>)
        : {};
    const childRequired = new Set(field.required ?? []);
    return (
      <fieldset className="space-y-3 rounded-md border border-border p-3">
        <legend className="px-1 text-label font-medium text-foreground">
          {title}
          {required ? <span className="ml-0.5 text-destructive">*</span> : null}
        </legend>
        {field.description ? <FieldHint text={field.description} /> : null}
        {Object.entries(field.properties ?? {}).map(([childName, child]) => (
          <ConfigField
            key={childName}
            name={childName}
            field={child}
            required={childRequired.has(childName)}
            value={group[childName]}
            onChange={(next) => {
              const updated = { ...group };
              if (next === undefined || next === "") delete updated[childName];
              else updated[childName] = next;
              onChange(Object.keys(updated).length > 0 ? updated : undefined);
            }}
            projectId={projectId}
            formValue={formValue}
          />
        ))}
      </fieldset>
    );
  }

  if (field.type === "boolean") {
    const checked = effective === true;
    return (
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <FieldLabel title={title} required={required} />
          {field.description ? <FieldHint text={field.description} /> : null}
        </div>
        <Toggle checked={checked} onChange={onChange} label={title} />
      </div>
    );
  }

  const enumValues = (field.enum ?? []).filter(
    (option): option is string => typeof option === "string",
  );
  const segmented = enumValues.length > 0 && enumValues.length <= 4;

  return (
    <div className="space-y-1.5">
      <FieldLabel
        title={title}
        required={required}
        htmlFor={segmented ? undefined : inputId}
      />
      {segmented ? (
        <Segmented
          options={enumValues}
          value={typeof effective === "string" ? effective : ""}
          onChange={onChange}
        />
      ) : enumValues.length > 0 ? (
        <select
          id={inputId}
          value={typeof effective === "string" ? effective : ""}
          onChange={(event) => onChange(event.target.value)}
          className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm outline-none transition-[color,box-shadow] focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/30"
        >
          <option value="">{i18nT("Choose…")}</option>
          {enumValues.map((option) => (
            <option key={option} value={option}>
              {humanize(option)}
            </option>
          ))}
        </select>
      ) : isMultiline(name, field) ? (
        <textarea
          id={inputId}
          value={typeof effective === "string" ? effective : ""}
          onChange={(event) => onChange(event.target.value)}
          rows={4}
          placeholder={field.description ?? undefined}
          className="min-h-24 w-full resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none transition-[color,box-shadow] focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/30"
        />
      ) : field.type === "array" ? (
        <textarea
          id={inputId}
          value={
            Array.isArray(effective)
              ? effective.filter((item) => typeof item === "string").join("\n")
              : ""
          }
          onChange={(event) => {
            const items = event.target.value
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean);
            onChange(items.length > 0 ? items : undefined);
          }}
          rows={3}
          placeholder={i18nT("One value per line")}
          className="min-h-16 w-full resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none transition-[color,box-shadow] focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/30"
        />
      ) : field.type === "number" || field.type === "integer" ? (
        <Input
          id={inputId}
          type="number"
          value={typeof effective === "number" ? effective : ""}
          onChange={(event) => {
            const raw = event.target.value;
            if (raw === "") return onChange(undefined);
            const parsed =
              field.type === "integer" ? parseInt(raw, 10) : parseFloat(raw);
            onChange(Number.isNaN(parsed) ? undefined : parsed);
          }}
        />
      ) : (
        <Input
          id={inputId}
          type={field.format === "email" ? "email" : "text"}
          value={typeof effective === "string" ? effective : ""}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholderFor(name, field)}
        />
      )}
      {field.description ? <FieldHint text={field.description} /> : null}
    </div>
  );
}

function FieldLabel({
  title,
  required,
  htmlFor,
}: {
  title: string;
  required: boolean;
  htmlFor?: string;
}) {
  return (
    <label
      htmlFor={htmlFor}
      className="block text-label font-medium text-foreground"
    >
      {title}
      {required ? <span className="ml-0.5 text-destructive">*</span> : null}
    </label>
  );
}

function FieldHint({ text }: { text: string }) {
  return (
    <p className="text-caption leading-snug text-muted-foreground">{text}</p>
  );
}

function Segmented({
  options,
  value,
  onChange,
}: {
  options: string[];
  value: string;
  onChange: (next: string) => void;
}) {
  return (
    <div className="inline-flex w-full rounded-lg border border-border bg-muted/40 p-0.5">
      {options.map((option) => {
        const active = option === value;
        return (
          <button
            key={option}
            type="button"
            onClick={() => onChange(option)}
            className={cn(
              "flex-1 rounded-md px-3 py-1.5 text-label font-medium transition-colors",
              active
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {humanize(option)}
          </button>
        );
      })}
    </div>
  );
}

function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors",
        checked ? "bg-primary" : "bg-muted-foreground/30",
      )}
    >
      <span
        className={cn(
          "inline-block h-4 w-4 transform rounded-full bg-background shadow transition-transform",
          checked ? "translate-x-4" : "translate-x-0.5",
        )}
      />
    </button>
  );
}

/** A field that applies only to some choices (an email-only sender address)
 *  stays hidden until a sibling field holds one of them. */
function visibleFor(
  field: ConnectorFieldSchema,
  value: Record<string, unknown>,
  schema: ConnectorSchema,
): boolean {
  const conditions = field["x-lodge-visible-when"];
  if (!conditions) return true;
  return Object.entries(conditions).every(([sibling, allowed]) => {
    const current = value[sibling] ?? schema.properties?.[sibling]?.default;
    return typeof current === "string" && allowed.includes(current);
  });
}

function isMultiline(name: string, field: ConnectorFieldSchema): boolean {
  if (field.format === "textarea") return true;
  return /message|template|description|prompt|body|note/.test(name);
}

function placeholderFor(
  name: string,
  field: ConnectorFieldSchema,
): string | undefined {
  if (field.format === "email") return "name@company.com";
  return field.description ? undefined : humanize(name);
}

function humanize(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}
