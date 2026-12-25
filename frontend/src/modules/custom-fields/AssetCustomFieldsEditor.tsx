import { IconLoader2 } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import { Input } from "@/components/ui/input";
import type { AssetKind } from "@/modules/workspace/api";
import {
  fetchCustomFieldBundle,
  upsertCustomFieldValue,
  type CustomFieldBundle,
  type CustomFieldSchema,
} from "./api";
import { nativeSelectCls } from "./styles";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface AssetCustomFieldsEditorProps {
  projectId: string;
  assetKind: AssetKind;
  assetId: string;
}

type LoadState =
  | { status: "loading" }
  | { status: "ready"; bundle: CustomFieldBundle }
  | { status: "error"; message: LocalizedText }
  | { status: "empty" }; // admin hasn't defined any fields for this kind

/** Renders the admin-defined custom fields for this asset kind with
 * the asset's current values. Each field type gets an appropriate
 * control; edits PUT immediately on blur/change and display a toast.
 *
 * Hides itself entirely when no schema is defined — the user never
 * sees a "No custom fields" placeholder for kinds that don't use
 * them. */
export function AssetCustomFieldsEditor({
  projectId,
  assetKind,
  assetId,
}: AssetCustomFieldsEditorProps) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const reload = useCallback(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) setState({ status: "loading" });
    });
    fetchCustomFieldBundle(projectId, assetKind, assetId)
      .then((bundle) => {
        if (cancelled) return;
        setState(
          bundle.fields.length === 0
            ? { status: "empty" }
            : { status: "ready", bundle },
        );
      })
      .catch((err) => {
        if (cancelled) return;
        setState({
          status: "error",
          message:
            err instanceof Error ? err.message : defineText("Failed to load"),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, assetKind, assetId]);

  useEffect(() => {
    const teardown = reload();
    return teardown;
  }, [reload]);

  const saveValue = useCallback(
    async (field: CustomFieldSchema, value: unknown) => {
      try {
        const saved = await upsertCustomFieldValue(
          projectId,
          assetKind,
          assetId,
          field.field_name,
          value,
        );
        if (!mounted.current) return;
        setState((prev) => {
          if (prev.status !== "ready") return prev;
          const next = prev.bundle.values.filter(
            (v) => v.field_name !== field.field_name,
          );
          next.push(saved);
          return {
            status: "ready",
            bundle: { ...prev.bundle, values: next },
          };
        });
        toast.success(i18nT("Saved {value0}", { value0: field.field_name }));
      } catch (err) {
        if (mounted.current) {
          toast.error(
            err instanceof Error ? err.message : i18nT("Failed to save"),
          );
        }
      }
    },
    [projectId, assetKind, assetId, i18nT],
  );

  if (state.status === "empty") {
    // Hide the card entirely when no schema is defined.
    return null;
  }

  if (state.status === "loading") {
    return (
      <AssetInfoSection
        title={i18nT("Custom fields")}
        data-testid="asset-custom-fields-editor"
      >
        <div className="text-muted-foreground flex items-center gap-2 text-sm">
          <IconLoader2 className="h-4 w-4 animate-spin" />
          {i18nT("Loading…")}
        </div>
      </AssetInfoSection>
    );
  }

  if (state.status === "error") {
    return (
      <AssetInfoSection
        title={i18nT("Custom fields")}
        data-testid="asset-custom-fields-editor"
      >
        <div className="text-sm text-destructive">{i18nT(state.message)}</div>
      </AssetInfoSection>
    );
  }

  const byName = new Map(state.bundle.values.map((v) => [v.field_name, v]));

  return (
    <AssetInfoSection
      title={i18nT("Custom fields")}
      data-testid="asset-custom-fields-editor"
    >
      <div className="space-y-2">
        {state.bundle.fields.map((field) => {
          const current = byName.get(field.field_name)?.value ?? null;
          return (
            <FieldRow
              key={field.id}
              field={field}
              currentValue={current}
              onSave={(v) => void saveValue(field, v)}
            />
          );
        })}
      </div>
    </AssetInfoSection>
  );
}

interface FieldRowProps {
  field: CustomFieldSchema;
  currentValue: unknown;
  onSave: (value: unknown) => void;
}

function FieldRow({ field, currentValue, onSave }: FieldRowProps) {
  return (
    <div className="flex flex-col gap-1">
      <label
        htmlFor={`cf-${field.id}`}
        className="text-foreground text-xs font-medium"
      >
        {field.field_name}
        {field.required && <span className="text-destructive ml-0.5">*</span>}
        <span className="text-muted-foreground ml-2 font-normal">
          {field.field_type}
        </span>
      </label>
      <FieldControl field={field} currentValue={currentValue} onSave={onSave} />
    </div>
  );
}

function FieldControl({ field, currentValue, onSave }: FieldRowProps) {
  const id = `cf-${field.id}`;
  const testId = `cf-input-${field.field_name}`;

  if (field.field_type === "text") {
    return (
      <TextControl
        key={`${field.id}:${typeof currentValue === "string" ? currentValue : ""}`}
        id={id}
        testId={testId}
        required={field.required}
        initial={typeof currentValue === "string" ? currentValue : ""}
        onSave={onSave}
      />
    );
  }

  if (field.field_type === "number") {
    return (
      <NumberControl
        key={`${field.id}:${typeof currentValue === "number" ? currentValue : ""}`}
        id={id}
        testId={testId}
        required={field.required}
        initial={typeof currentValue === "number" ? currentValue : null}
        onSave={onSave}
      />
    );
  }

  if (field.field_type === "boolean") {
    return (
      <BooleanControl
        key={`${field.id}:${currentValue === true}`}
        id={id}
        testId={testId}
        initial={currentValue === true}
        onSave={onSave}
      />
    );
  }

  // select
  return (
    <SelectControl
      id={id}
      testId={testId}
      required={field.required}
      options={field.options ?? []}
      initial={typeof currentValue === "string" ? currentValue : ""}
      onSave={onSave}
    />
  );
}

function TextControl({
  id,
  testId,
  required,
  initial,
  onSave,
}: {
  id: string;
  testId: string;
  required: boolean;
  initial: string;
  onSave: (v: unknown) => void;
}) {
  const [value, setValue] = useState(initial);
  return (
    <Input
      id={id}
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => {
        if (value === initial) return;
        onSave(value === "" && !required ? null : value);
      }}
      data-testid={testId}
    />
  );
}

function NumberControl({
  id,
  testId,
  required,
  initial,
  onSave,
}: {
  id: string;
  testId: string;
  required: boolean;
  initial: number | null;
  onSave: (v: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const [value, setValue] = useState(initial?.toString() ?? "");
  return (
    <Input
      id={id}
      type="number"
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => {
        const trimmed = value.trim();
        if (trimmed === "") {
          if (required) return;
          if (initial !== null) onSave(null);
          return;
        }
        const n = Number(trimmed);
        if (!Number.isFinite(n)) {
          toast.error(i18nT("Must be a number"));
          return;
        }
        if (n === initial) return;
        onSave(n);
      }}
      data-testid={testId}
    />
  );
}

function BooleanControl({
  id,
  testId,
  initial,
  onSave,
}: {
  id: string;
  testId: string;
  initial: boolean;
  onSave: (v: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  // Local state so the checkbox reflects the click immediately even
  // before the PUT resolves — matches TextControl / NumberControl.
  const [checked, setChecked] = useState(initial);
  return (
    <label className="inline-flex items-center gap-2 text-sm">
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={(e) => {
          setChecked(e.target.checked);
          onSave(e.target.checked);
        }}
        data-testid={testId}
        className="text-primary border-border h-4 w-4 cursor-pointer rounded"
      />
      <span className="text-muted-foreground">
        {checked ? i18nT("true") : i18nT("false")}
      </span>
    </label>
  );
}

function SelectControl({
  id,
  testId,
  required,
  options,
  initial,
  onSave,
}: {
  id: string;
  testId: string;
  required: boolean;
  options: string[];
  initial: string;
  onSave: (v: unknown) => void;
}) {
  return (
    <select
      id={id}
      value={initial}
      onChange={(e) => {
        const next = e.target.value;
        if (next === initial) return;
        onSave(next === "" ? null : next);
      }}
      data-testid={testId}
      className={nativeSelectCls}
    >
      {!required && <option value="">—</option>}
      {options.map((o) => (
        <option key={o} value={o}>
          {o}
        </option>
      ))}
    </select>
  );
}
