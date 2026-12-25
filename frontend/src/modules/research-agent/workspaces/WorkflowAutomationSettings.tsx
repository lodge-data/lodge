import { useEditorSession } from "@/hooks/useEditorSession";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import type {
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  FunctionRead,
} from "@/modules/pipelines/api";
import {
  coerceSettingValue,
  coerceStructuredSettingValue,
  configWithDraftSettings,
  nodeConfigSettingsWithDefaults,
  pruneUnsetSettings,
  settingsFields,
  settingsWithDefaults,
  validateRequiredSettings,
  validateSettingTypes,
  type SettingsField,
} from "./WorkflowAutomationSettingsModel";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface SettingsFieldOption {
  value: string;
  label: string;
}

export function NodeConfigEditor({
  node,
  nodeTypeDefinition,
  onSaveConfig,
  fieldOptions,
}: {
  node: ManagedPipelineNodeRead;
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
  onSaveConfig?: (
    nodeKey: string,
    config: Record<string, unknown>,
  ) => Promise<void>;
  fieldOptions?: Record<string, SettingsFieldOption[]>;
}) {
  const { t: i18nT } = useI18n();
  const fields = useMemo(
    () => settingsFields(configSchemaFromNodeType(nodeTypeDefinition)),
    [nodeTypeDefinition],
  );
  const storageKey =
    node.node_type === "connector_sync" ? "connector_config" : null;
  const [draft, setDraft] = useState<Record<string, unknown>>(() =>
    nodeConfigSettingsWithDefaults(node.config, fields, storageKey),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEditorSession(true, JSON.stringify([node.definition_id, node.node_key, node.node_type, fields]), () => {
    setDraft(nodeConfigSettingsWithDefaults(node.config, fields, storageKey));
    setError(null);
  });

  if (fields.length === 0) return null;
  const primaryFields = fields.filter((field) => !fieldAdvanced(field));
  const advancedFields = fields.filter(fieldAdvanced);

  async function save() {
    if (!onSaveConfig) return;
    const validationError = validateRequiredSettings(fields, draft);
    if (validationError) {
      setError(validationError);
      return;
    }
    const typeError = validateSettingTypes(fields, draft);
    if (typeError) {
      setError(typeError);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onSaveConfig(
        node.node_key,
        configWithDraftSettings(node.config, fields, draft, storageKey),
      );
    } catch (exc) {
      setError(
        exc instanceof Error ? exc.message : defineSourceText("Failed to save node config"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="rounded border border-border bg-muted/30 p-2">
      <div className="mb-2 text-xs font-medium text-foreground">
        {i18nT("Settings")}
      </div>
      <div className="space-y-2">
        {primaryFields.map((field) => (
          <SettingField
            key={field.name}
            field={field}
            value={draft[field.name]}
            options={fieldOptions?.[field.name]}
            onChange={(value) =>
              setDraft((current) => ({ ...current, [field.name]: value }))
            }
          />
        ))}
      </div>
      {advancedFields.length > 0 ? (
        <details className="mt-2 rounded border border-border bg-background/60 p-2">
          <summary className="cursor-pointer text-xs font-medium text-foreground">
            {i18nT("Advanced")}
          </summary>
          <div className="mt-2 space-y-2">
            {advancedFields.map((field) => (
              <SettingField
                key={field.name}
                field={field}
                value={draft[field.name]}
                options={fieldOptions?.[field.name]}
                onChange={(value) =>
                  setDraft((current) => ({ ...current, [field.name]: value }))
                }
              />
            ))}
          </div>
        </details>
      ) : null}
      {error ? (
        <div className="mt-2 rounded border border-destructive/30 bg-destructive/10 px-2 py-1.5 text-xs text-destructive">
          {error}
        </div>
      ) : null}
      <Button
        type="button"
        size="sm"
        className="mt-2 h-7"
        disabled={saving || !onSaveConfig}
        onClick={() => void save()}
      >
        {saving ? i18nT("Saving") : i18nT("Save node settings")}
      </Button>
    </div>
  );
}

export function FunctionSettingsEditor({
  node,
  functionAsset,
  onSaveSettings,
}: {
  node: ManagedPipelineNodeRead;
  functionAsset: FunctionRead;
  onSaveSettings?: (
    nodeKey: string,
    settings: Record<string, unknown>,
    inputRowLimit: number,
  ) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const fields = useMemo(
    () => settingsFields(functionAsset.settings_schema),
    [functionAsset.settings_schema],
  );
  const [draft, setDraft] = useState<Record<string, unknown>>(() =>
    settingsWithDefaults(node, fields),
  );
  const [inputRowLimit, setInputRowLimit] = useState(() =>
    inputRowLimitFromNode(node),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEditorSession(true, JSON.stringify([node.definition_id, node.node_key, functionAsset.id, fields]), () => {
    setDraft(settingsWithDefaults(node, fields));
    setInputRowLimit(inputRowLimitFromNode(node));
    setError(null);
  });

  async function save() {
    if (!onSaveSettings) return;
    const validationError = validateRequiredSettings(fields, draft);
    if (validationError) {
      setError(validationError);
      return;
    }
    if (
      !Number.isInteger(inputRowLimit) ||
      inputRowLimit < 1 ||
      inputRowLimit > 5000
    ) {
      setError(defineSourceText("Input rows must be between 1 and 5000"));
      return;
    }
    const typeError = validateSettingTypes(fields, draft);
    if (typeError) {
      setError(typeError);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onSaveSettings(
        node.node_key,
        pruneUnsetSettings(draft),
        inputRowLimit,
      );
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : defineSourceText("Failed to save settings"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="rounded border border-border bg-muted/30 p-2">
      <div className="mb-2 text-xs font-medium text-foreground">
        {i18nT("Settings")}
      </div>
      <div className="space-y-2">
        <label className="block">
          <FieldLabel
            label={defineSourceText("Input rows")}
            description={defineSourceText("Rows hydrated from each upstream table for this functionAsset.")}
          />
          <input
            type="number"
            min={1}
            max={5000}
            value={String(inputRowLimit)}
            onChange={(event) => setInputRowLimit(Number(event.target.value))}
            className="w-full rounded border border-input bg-background px-2 py-1 text-xs"
          />
        </label>
        {fields.map((field) => (
          <SettingField
            key={field.name}
            field={field}
            value={draft[field.name]}
            onChange={(value) =>
              setDraft((current) => ({ ...current, [field.name]: value }))
            }
          />
        ))}
      </div>
      {error ? (
        <div className="mt-2 rounded border border-destructive/30 bg-destructive/10 px-2 py-1.5 text-xs text-destructive">
          {error}
        </div>
      ) : null}
      <Button
        type="button"
        size="sm"
        className="mt-2 h-7"
        disabled={saving || !onSaveSettings}
        onClick={() => void save()}
      >
        {saving ? i18nT("Saving") : i18nT("Save settings")}
      </Button>
    </div>
  );
}

function inputRowLimitFromNode(node: ManagedPipelineNodeRead): number {
  const raw = node.config.input_row_limit;
  return typeof raw === "number" &&
    Number.isInteger(raw) &&
    raw >= 1 &&
    raw <= 5000
    ? raw
    : 500;
}

function configSchemaFromNodeType(
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null,
): Record<string, unknown> {
  const properties = recordValue(
    nodeTypeDefinition?.draft_config_schema?.properties,
  );
  const configSchema = recordValue(properties?.config);
  if (configSchema?.type === "object") return configSchema;
  const draftSchema = recordValue(nodeTypeDefinition?.draft_config_schema);
  return draftSchema?.type === "object" ? draftSchema : {};
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function SettingField({
  field,
  value,
  options,
  onChange,
}: {
  field: SettingsField;
  value: unknown;
  options?: SettingsFieldOption[];
  onChange: (value: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const label = `${field.title || field.name}${field.required ? " *" : ""}`;
  const placeholder = fieldPlaceholder(field);
  const selectOptions =
    options && options.length > 0
      ? options
      : field.enumValues.map((option) => ({ value: option, label: option }));
  if (selectOptions.length > 0) {
    return (
      <label className="block">
        <FieldLabel label={label} description={field.description} />
        <select
          value={typeof value === "string" ? value : ""}
          onChange={(event) => onChange(event.target.value)}
          className="w-full rounded border border-input bg-background px-2 py-1 text-xs"
        >
          <option value="">{i18nT("Unset")}</option>
          {selectOptions.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
    );
  }
  if (field.type === "boolean") {
    return (
      <label className="flex items-center gap-2 text-xs">
        <input
          type="checkbox"
          checked={value === true}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span>{label}</span>
      </label>
    );
  }
  if (field.type === "object" || field.type === "array") {
    if (field.type === "object" && field.children.length > 0) {
      const record =
        value !== null && typeof value === "object" && !Array.isArray(value)
          ? (value as Record<string, unknown>)
          : {};
      return (
        <fieldset className="rounded border border-border bg-background/60 p-2">
          <legend className="px-1 text-caption text-muted-foreground">
            {label}
          </legend>
          {field.description ? (
            <div className="mb-2 text-caption text-muted-foreground/80">
              {field.description}
            </div>
          ) : null}
          <div className="space-y-2">
            {field.children.map((child) => (
              <SettingField
                key={child.name}
                field={child}
                value={record[child.name]}
                options={undefined}
                onChange={(childValue) =>
                  onChange({ ...record, [child.name]: childValue })
                }
              />
            ))}
          </div>
        </fieldset>
      );
    }
    return (
      <label className="block">
        <FieldLabel label={label} description={field.description} />
        <textarea
          value={structuredSettingText(value, field.type)}
          onChange={(event) =>
            onChange(coerceStructuredSettingValue(event.target.value, field))
          }
          rows={4}
          placeholder={placeholder ?? undefined}
          className="w-full rounded border border-input bg-background px-2 py-1 text-xs"
        />
      </label>
    );
  }
  return (
    <label className="block">
      <FieldLabel label={label} description={field.description} />
      <input
        type={
          field.type === "number" || field.type === "integer"
            ? "number"
            : "text"
        }
        value={value == null ? "" : String(value)}
        onChange={(event) =>
          onChange(coerceSettingValue(event.target.value, field))
        }
        placeholder={placeholder ?? undefined}
        className="w-full rounded border border-input bg-background px-2 py-1 text-xs"
      />
    </label>
  );
}

function structuredSettingText(value: unknown, type: string): string {
  if (value === undefined || value === null || value === "") return "";
  if (type === "array" && Array.isArray(value)) {
    return value.map((item) => String(item)).join("\n");
  }
  if (
    type === "object" &&
    value !== null &&
    typeof value === "object" &&
    !Array.isArray(value)
  ) {
    return Object.entries(value as Record<string, unknown>)
      .map(([key, item]) => `${key}=${String(item ?? "")}`)
      .join("\n");
  }
  return String(value);
}

function FieldLabel({
  label,
  description,
}: {
  label: string;
  description: string | null;
}) {
  return (
    <>
      <span className="mb-1 block text-caption text-muted-foreground">
        {label}
      </span>
      {description ? (
        <span className="mb-1 block text-caption text-muted-foreground/80">
          {description}
        </span>
      ) : null}
    </>
  );
}

function fieldAdvanced(field: SettingsField): boolean {
  return field.presentation.advanced === true;
}

function fieldPlaceholder(field: SettingsField): string | null {
  const raw = field.presentation.placeholder;
  return typeof raw === "string" && raw.trim() ? raw : null;
}
