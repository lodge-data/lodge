import { useState } from "react";
import type { ConnectorWriteField, ConnectorWriteRecordType } from "@/api/connectorWriteTypes";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  applicableFields,
  fieldText,
  fieldValue,
} from "./connectorWriteFieldsModel";

/** The provider record an action writes, one input per provider field.
 *  Values may insert action inputs with {{input}}, which is how an automation
 *  fills a Slack message or Asana task from the object it fired on. Stored as
 *  `record_template`. Apps whose records are one free-form object (QuickBooks)
 *  declare no fields and keep taking the record as an action input. */
export function ConnectorWriteFields({
  recordType,
  config,
  setConfig,
  inputNames,
}: {
  recordType: ConnectorWriteRecordType | undefined;
  config: Record<string, unknown>;
  setConfig: (key: string, value: unknown) => void;
  inputNames: string[];
}) {
  const { t: i18nT } = useI18n();
  const operation = typeof config.operation === "string" ? config.operation : "";
  if (!recordType || !operation || recordType.fields.length === 0) return null;
  const template =
    config.record_template && typeof config.record_template === "object"
      ? (config.record_template as Record<string, unknown>)
      : {};

  function setField(name: string, value: unknown) {
    const next = { ...template };
    if (value === undefined) delete next[name];
    else next[name] = value;
    setConfig("record_template", Object.keys(next).length ? next : undefined);
  }

  return (
    <fieldset className="min-w-0 space-y-3">
      <legend className="text-xs font-medium">
        {i18nT("{recordType} fields", { recordType: recordType.label })}
      </legend>
      <p className="text-xs text-muted-foreground">
        {inputNames.length
          ? i18nT("Insert an action input with {placeholder}. Inputs: {names}.", {
              placeholder: "{{input}}",
              names: inputNames.join(", "),
            })
          : i18nT("Add action inputs to fill these fields from the object an action runs on.")}
      </p>
      {applicableFields(recordType.fields, operation).map((field) => (
        <WriteFieldEditor
          key={`${recordType.name}:${operation}:${field.name}`}
          field={field}
          required={field.required_for.includes(operation)}
          value={template[field.name]}
          onChange={(value) => setField(field.name, value)}
        />
      ))}
    </fieldset>
  );
}

function WriteFieldEditor({
  field,
  required,
  value,
  onChange,
}: {
  field: ConnectorWriteField;
  required: boolean;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  // Local text keeps partial lines (such as "Status =") while typing.
  const [text, setText] = useState(() => fieldText(field.kind, value));
  const label = field.label;
  function change(next: string) {
    setText(next);
    onChange(fieldValue(field.kind, next));
  }
  return (
    <label className="block text-xs">
      {label}
      {required ? <span className="ml-0.5 text-destructive">*</span> : null}
      {field.kind === "text" ? (
        <Input
          aria-label={label}
          className="h-8 text-xs"
          value={text}
          onChange={(event) => change(event.target.value)}
        />
      ) : (
        <textarea
          aria-label={label}
          className="min-h-16 w-full min-w-0 rounded-md border border-input bg-transparent px-2 py-1 text-xs"
          rows={3}
          value={text}
          placeholder={
            field.kind === "json"
              ? i18nT("JSON")
              : field.kind === "list"
                ? i18nT("One value per line")
                : i18nT("One name = value per line")
          }
          onChange={(event) => change(event.target.value)}
        />
      )}
      <span className="mt-0.5 block text-caption text-muted-foreground">{field.description}</span>
    </label>
  );
}
