import { useMemo } from "react";

import { cn } from "@/lib/utils";

import { useOntologyVocabulary } from "./ontologyVocabulary";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";

// --- Operational state: where objects are in their workflow.

const STATE_OPS = [
  { op: "is", label: defineText("In state... (pick below)") },
  { op: "is_not", label: defineText("Not in state... (pick below)") },
  { op: "has_none", label: defineText("No state yet") },
  { op: "has_any", label: defineText("In any state") },
] as const;

export function ObjectStatePicker({
  projectId,
  value,
  onChange,
  selectedEntityTypes,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
  selectedEntityTypes?: string[];
}) {
  const { t: i18nT } = useI18n();
  const vocabulary = useOntologyVocabulary(projectId);
  const record =
    value && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : {};
  const op = typeof record.op === "string" ? record.op : "";
  const values = Array.isArray(record.values)
    ? record.values.filter((item): item is string => typeof item === "string")
    : [];

  // Offer states declared on the selected types (or every type when none).
  const stateOptions = useMemo(() => {
    const types = vocabulary?.entityTypes ?? [];
    const scoped =
      selectedEntityTypes && selectedEntityTypes.length > 0
        ? types.filter((type) => selectedEntityTypes.includes(type.name))
        : types;
    const seen = new Map<string, string>();
    for (const type of scoped) {
      for (const state of type.states) {
        if (!seen.has(state.name)) seen.set(state.name, state.display_name);
      }
    }
    return Array.from(seen, ([name, label]) => ({ name, label }));
  }, [vocabulary, selectedEntityTypes]);

  function commit(patch: Record<string, unknown>) {
    const next = { op, values, ...patch };
    if (!next.op) {
      onChange(undefined);
      return;
    }
    const needsValues = next.op === "is" || next.op === "is_not";
    onChange({
      op: next.op,
      ...(needsValues ? { values: next.values } : {}),
    });
  }

  return (
    <div className="space-y-2 rounded-md border border-border/70 bg-muted/20 p-2.5">
      <select
        value={op}
        onChange={(event) => commit({ op: event.target.value })}
        className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm outline-none dark:bg-input/30"
      >
        <option value="">{i18nT("Any workflow state")}</option>
        {STATE_OPS.map((option) => (
          <option key={option.op} value={option.op}>
            {i18nT(option.label)}
          </option>
        ))}
      </select>
      {op === "is" || op === "is_not" ? (
        <div className="flex flex-wrap gap-1">
          {stateOptions.map((state) => {
            const active = values.includes(state.name);
            return (
              <button
                key={state.name}
                type="button"
                onClick={() =>
                  commit({
                    values: active
                      ? values.filter((item) => item !== state.name)
                      : [...values, state.name],
                  })
                }
                className={cn(
                  "rounded-full border px-2 py-0.5 text-caption",
                  active
                    ? "selection-glass font-medium text-foreground"
                    : "border-border text-muted-foreground hover:text-foreground",
                )}
              >
                {state.label}
              </button>
            );
          })}
          {stateOptions.length === 0 ? (
            <span className="text-caption text-muted-foreground">
              {i18nT("No workflow states declared on the selected types.")}
            </span>
          ) : null}
        </div>
      ) : null}
      {op ? (
        <button
          type="button"
          onClick={() => onChange(undefined)}
          className="text-caption text-muted-foreground underline-offset-2 hover:underline"
        >
          {i18nT("Clear state condition")}
        </button>
      ) : null}
    </div>
  );
}
