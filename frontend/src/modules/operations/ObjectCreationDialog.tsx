import { useEditorSession } from "@/hooks/useEditorSession";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import { Input } from "@/components/ui/input";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import type { RuntimeObjectType } from "./types";

const STEPS = [defineText("Choose a work kind"), defineText("Enter work item details"), defineText("Review")];

export function ObjectCreationDialog({
  open,
  projectId,
  types,
  initialType,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  projectId: string;
  types: RuntimeObjectType[];
  initialType: string | null;
  onOpenChange: (open: boolean) => void;
  onCreated: (object: { id: string; entity_type: string }) => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [typeName, setTypeName] = useState(initialType ?? types[0]?.name ?? "");
  const [definitions, setDefinitions] = useState<EntityType[]>([]);
  const [name, setName] = useState("");
  const [context, setContext] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEditorSession(open, JSON.stringify([projectId, initialType]), () => {
    setStep(0);
    setTypeName(initialType ?? types[0]?.name ?? "");
    setName("");
    setContext("");
    setValues({});
    setError(null);
    setLoading(true);
    const controller = new AbortController();
    const params = new URLSearchParams({
      project_id: projectId,
      include_deprecated: "false",
      include_operations: "false",
    });
    void apiFetch<EntityType[]>(`/admin/entity-types?${params.toString()}`, {
      signal: controller.signal,
    })
      .then((rows) => {
        if (!controller.signal.aborted) setDefinitions(rows);
      })
      .catch((cause) => {
        if ((cause as { name?: string }).name !== "AbortError") {
          setError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Unable to load details"),
          );
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  });

  const type = definitions.find((item) => item.name === typeName) ?? null;
  const properties = useMemo(
    () =>
      (type?.properties ?? [])
        .map(normalizeProperty)
        .filter(
          (property): property is PropertyDefinition => property !== null,
        ),
    [type?.properties],
  );
  const missingRequired = properties.some(
    (property) => property.required && !values[property.name]?.trim(),
  );

  async function createObject() {
    setSaving(true);
    setError(null);
    try {
      const propertiesPayload = Object.fromEntries(
        properties.flatMap((property) => {
          const raw = values[property.name]?.trim() ?? "";
          return raw
            ? [[property.name, parsePropertyValue(property.type, raw)]]
            : [];
        }),
      );
      const created = await apiFetch<{ id: string; entity_type: string }>(
        "/ontology/entities",
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            entity_type: typeName,
            canonical_name: name.trim(),
            properties: propertiesPayload,
            context_summary: context.trim(),
          }),
        },
      );
      toast.success(defineSourceText("Work item created"));
      onCreated(created);
      onOpenChange(false);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : defineSourceText("Unable to create work item"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={i18nT("New work item")}
      steps={STEPS.map((label) => i18nT(label))}
      step={step}
      busy={saving || loading}
      error={error}
      canContinue={
        step === 0
          ? Boolean(typeName) && !loading
          : step === 1
            ? Boolean(name.trim()) && !missingRequired
            : true
      }
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => void createObject()}
      submitLabel={i18nT("Create work item")}
    >
      {step === 0 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              {i18nT("What kind of work is this?")}
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {i18nT("Choose a work kind defined in Blueprint.")}
            </p>
          </div>
          <div className="divide-y divide-border border border-border">
            {types.map((item) => (
              <label
                key={item.name}
                className="flex cursor-pointer gap-3 p-3 hover:bg-surface-hover"
              >
                <input
                  className="mt-1"
                  type="radio"
                  checked={typeName === item.name}
                  onChange={() => {
                    setTypeName(item.name);
                    setValues({});
                  }}
                />
                <span>
                  <span className="block text-sm font-medium">
                    {item.display_name}
                  </span>
                  <span className="block text-xs text-muted-foreground">
                    {item.name}
                  </span>
                </span>
              </label>
            ))}
          </div>
        </div>
      ) : null}
      {step === 1 ? (
        <div className="space-y-5">
          <div>
            <h3 className="text-base font-semibold">{i18nT("Describe the work item")}</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {i18nT("It will start in the stage chosen for this kind.")}
            </p>
          </div>
          <label className="block text-xs font-medium">
            Name
            <Input
              className="mt-1 h-9"
              value={name}
              onChange={(event) => setName(event.target.value)}
              autoFocus
            />
          </label>
          {properties.length ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {properties.map((property) => (
                <PropertyField
                  key={property.name}
                  property={property}
                  value={values[property.name] ?? ""}
                  onChange={(value) =>
                    setValues((current) => ({
                      ...current,
                      [property.name]: value,
                    }))
                  }
                />
              ))}
            </div>
          ) : null}
          <label className="block text-xs font-medium">
            Context{" "}
            <span className="font-normal text-muted-foreground">
              (optional)
            </span>
            <textarea
              className="mt-1 min-h-20 w-full border border-border bg-background px-2 py-1.5 text-sm"
              value={context}
              onChange={(event) => setContext(event.target.value)}
              placeholder={i18nT("Why this work item exists or what people should know")}
            />
          </label>
        </div>
      ) : null}
      {step === 2 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">{i18nT("Review the work item")}</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {i18nT("The work item will be created immediately and appear in Work items.")}
            </p>
          </div>
          <dl className="divide-y divide-border border border-border text-sm">
            <Summary label={i18nT("Kind")} value={type?.display_name ?? typeName} />
            <Summary label="Name" value={name.trim()} />
            {properties.flatMap((property) =>
              values[property.name]?.trim()
                ? [
                    <Summary
                      key={property.name}
                      label={property.name}
                      value={values[property.name]}
                    />,
                  ]
                : [],
            )}
            {context.trim() ? (
              <Summary label="Context" value={context.trim()} />
            ) : null}
          </dl>
        </div>
      ) : null}
    </ConfigurationWalkthrough>
  );
}

interface PropertyDefinition {
  name: string;
  type: string;
  required: boolean;
  enumValues: string[];
}

function normalizeProperty(
  raw: Record<string, unknown>,
): PropertyDefinition | null {
  if (typeof raw.name !== "string" || !raw.name.trim()) return null;
  return {
    name: raw.name,
    type: typeof raw.type === "string" ? raw.type : "string",
    required: raw.required === true,
    enumValues: Array.isArray(raw.enum_values)
      ? raw.enum_values.filter(
          (value): value is string => typeof value === "string",
        )
      : [],
  };
}

function PropertyField({
  property,
  value,
  onChange,
}: {
  property: PropertyDefinition;
  value: string;
  onChange: (value: string) => void;
}) {
  const label = `${property.name}${property.required ? " *" : ""}`;
  if (property.type === "boolean") {
    return (
      <label className="text-xs font-medium">
        {label}
        <select
          className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
          value={value}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">Not set</option>
          <option value="true">Yes</option>
          <option value="false">No</option>
        </select>
      </label>
    );
  }
  if (property.type === "enum" && property.enumValues.length) {
    return (
      <label className="text-xs font-medium">
        {label}
        <select
          className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
          value={value}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">Choose</option>
          {property.enumValues.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>
    );
  }
  const inputType = ["integer", "number", "float"].includes(property.type)
    ? "number"
    : property.type === "date"
      ? "date"
      : property.type === "datetime"
        ? "datetime-local"
        : "text";
  return (
    <label className="text-xs font-medium">
      {label}
      <Input
        className="mt-1 h-9"
        type={inputType}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

function parsePropertyValue(type: string, value: string): unknown {
  if (type === "boolean") return value === "true";
  if (type === "integer") return Number.parseInt(value, 10);
  if (type === "number" || type === "float") return Number(value);
  return value;
}

function Summary({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-3 px-3 py-2.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="break-words font-medium">{value}</dd>
    </div>
  );
}
