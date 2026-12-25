import { useEffect, useRef, useState } from "react";
import { IconPlus, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";

import { isRecord } from "../pipelineOutputPreviews";
import { COMPACT_SELECT_CLASS, triggerBinding, triggerBindingPath } from "./inspectorConfigFields";
import { useTriggerFields } from "./pipelineStepContext";
import { TriggerFieldSelect } from "./TriggerBinding";

type ValueKind = "text" | "number" | "boolean" | "trigger" | "saved";

interface NamedValueRow {
  id: number;
  name: string;
  kind: ValueKind;
  /** The literal for text/number/boolean, the field path for trigger, the
   *  untouched saved value for a list or group set outside this editor. */
  value: unknown;
}

/**
 * A flat set of named values, such as the run parameters a Predict step hands
 * its model. Each value is a fixed text, number or yes/no, or a field of the
 * trigger payload, so a pipeline that scores one uploaded game can tell the
 * model which game.
 */
export function NamedValuesEditor({
  value,
  onChange,
  emptyText,
  reservedNames = [],
}: {
  value: unknown;
  onChange: (next: unknown) => void;
  /** Shown when there are no values: what happens without any. */
  emptyText?: string;
  /** Names the pipeline sets itself, which this setting may not use. */
  reservedNames?: string[];
}) {
  const { t: i18nT } = useI18n();
  const triggerFields = useTriggerFields();
  const nextId = useRef(0);
  const emitted = useRef<string | null>(null);
  const [rows, setRows] = useState<NamedValueRow[]>(() => rowsFrom(value, nextId));

  // A save or a reload replaces the value from outside; rebuild the rows then,
  // but not for the value this editor just emitted.
  useEffect(() => {
    const incoming = JSON.stringify(value ?? null);
    if (incoming === emitted.current) return;
    setRows(rowsFrom(value, nextId));
  }, [value]);

  function update(next: NamedValueRow[]) {
    setRows(next);
    const values = valuesFrom(next);
    emitted.current = JSON.stringify(values ?? null);
    onChange(values);
  }

  function patch(id: number, change: Partial<NamedValueRow>) {
    update(rows.map((row) => (row.id === id ? { ...row, ...change } : row)));
  }

  const names = rows.map((row) => row.name.trim());
  return (
    <div className="min-w-0 space-y-2">
      {rows.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          {emptyText ?? i18nT("No values.")}
        </p>
      ) : null}
      {rows.map((row) => {
        const name = row.name.trim();
        const problem =
          reservedNames.includes(name)
            ? i18nT("The pipeline sets this value itself.")
            : name && names.filter((other) => other === name).length > 1
              ? i18nT("Two values share this name. Only the last is used.")
              : null;
        return (
          <div key={row.id} className="space-y-1">
            <div className="flex min-w-0 items-center gap-1.5">
              <Input
                aria-label={i18nT("Value name")}
                value={row.name}
                onChange={(event) => patch(row.id, { name: event.target.value })}
                placeholder={i18nT("Name")}
                className="h-8 min-w-0 flex-1 text-xs"
              />
              <select
                aria-label={i18nT("Value type for {value0}", { value0: name || i18nT("new value") })}
                value={row.kind}
                onChange={(event) => {
                  const kind = event.target.value as ValueKind;
                  patch(row.id, { kind, value: initialValue(kind, triggerFields) });
                }}
                className="h-8 w-32 shrink-0 rounded border border-input bg-background px-2 text-xs"
              >
                <option value="text">{i18nT("Text")}</option>
                <option value="number">{i18nT("Number")}</option>
                <option value="boolean">{i18nT("Yes or no")}</option>
                {triggerFields.length > 0 || row.kind === "trigger" ? (
                  <option value="trigger">{i18nT("From trigger")}</option>
                ) : null}
                {row.kind === "saved" ? (
                  <option value="saved">{i18nT("Saved list or group")}</option>
                ) : null}
              </select>
              <CompactIconButton
                label={i18nT("Remove {value0}", { value0: name || i18nT("new value") })}
                onClick={() => update(rows.filter((other) => other.id !== row.id))}
              >
                <IconX className="h-3.5 w-3.5" />
              </CompactIconButton>
            </div>
            <NamedValueInput
              row={row}
              label={name || i18nT("new value")}
              triggerFields={triggerFields}
              onChange={(next) => patch(row.id, { value: next })}
            />
            {problem ? (
              <p role="alert" className="text-xs text-destructive">
                {problem}
              </p>
            ) : null}
          </div>
        );
      })}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-7 text-xs"
        onClick={() =>
          update([...rows, { id: nextId.current++, name: "", kind: "text", value: "" }])
        }
      >
        <IconPlus className="h-3.5 w-3.5" />
        {i18nT("Add value")}
      </Button>
    </div>
  );
}

function NamedValueInput({
  row,
  label,
  triggerFields,
  onChange,
}: {
  row: NamedValueRow;
  label: string;
  triggerFields: string[];
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const ariaLabel = i18nT("Value for {value0}", { value0: label });
  switch (row.kind) {
    case "trigger":
      return (
        <TriggerFieldSelect
          label={label}
          fields={triggerFields}
          value={typeof row.value === "string" ? row.value : ""}
          onChange={onChange}
        />
      );
    case "boolean":
      return (
        <select
          aria-label={ariaLabel}
          value={row.value === true ? "true" : "false"}
          onChange={(event) => onChange(event.target.value === "true")}
          className={COMPACT_SELECT_CLASS}
        >
          <option value="true">{i18nT("Yes")}</option>
          <option value="false">{i18nT("No")}</option>
        </select>
      );
    case "number":
      return (
        <Input
          aria-label={ariaLabel}
          type="number"
          value={typeof row.value === "number" ? row.value : ""}
          onChange={(event) => {
            const parsed = parseFloat(event.target.value);
            onChange(Number.isNaN(parsed) ? null : parsed);
          }}
          className="h-8 text-xs"
        />
      );
    case "saved":
      return (
        <p className="text-xs text-muted-foreground">{describeSaved(row.value, i18nT)}</p>
      );
    case "text":
      return (
        <Input
          aria-label={ariaLabel}
          value={typeof row.value === "string" ? row.value : ""}
          onChange={(event) => onChange(event.target.value)}
          className="h-8 text-xs"
        />
      );
  }
}

function rowsFrom(value: unknown, nextId: { current: number }): NamedValueRow[] {
  if (!isRecord(value)) return [];
  return Object.entries(value).map(([name, raw]) => {
    const path = triggerBindingPath(raw);
    return { id: nextId.current++, name, kind: kindOf(raw, path), value: path ?? raw };
  });
}

function kindOf(raw: unknown, path: string | null): ValueKind {
  if (path !== null) return "trigger";
  if (typeof raw === "boolean") return "boolean";
  if (typeof raw === "number") return "number";
  if (typeof raw === "string") return "text";
  return "saved";
}

/** Rows without a name or a number are drafts: they stay on screen, not in the config. */
function valuesFrom(rows: NamedValueRow[]): Record<string, unknown> | undefined {
  const entries = rows.flatMap((row): Array<[string, unknown]> => {
    const name = row.name.trim();
    if (!name) return [];
    if (row.kind === "trigger") {
      return typeof row.value === "string" && row.value
        ? [[name, triggerBinding(row.value)]]
        : [];
    }
    if (row.kind === "number" && typeof row.value !== "number") return [];
    return [[name, row.value]];
  });
  return entries.length > 0 ? Object.fromEntries(entries) : undefined;
}

function initialValue(kind: ValueKind, triggerFields: string[]): unknown {
  switch (kind) {
    case "text":
      return "";
    case "number":
      return null;
    case "boolean":
      return false;
    case "trigger":
      return triggerFields[0] ?? "";
    case "saved":
      return null;
  }
}

function describeSaved(
  value: unknown,
  i18nT: ReturnType<typeof useI18n>["t"],
): string {
  if (Array.isArray(value)) {
    return i18nT("A list of {value0} values, kept as saved.", { value0: value.length });
  }
  if (value && typeof value === "object") {
    return i18nT("A group of {value0} values, kept as saved.", {
      value0: Object.keys(value).length,
    });
  }
  return i18nT("No value");
}
