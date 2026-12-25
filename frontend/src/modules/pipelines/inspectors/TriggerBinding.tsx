import type { ReactNode } from "react";

import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

import { COMPACT_SELECT_CLASS, triggerBinding, triggerBindingPath } from "./inspectorConfigFields";
import { useTriggerFields } from "./pipelineStepContext";

/**
 * A setting that either holds a fixed value or reads a field of the payload
 * that started the run. Offered only when the pipeline has a webhook trigger
 * to read from, or when the setting is already bound to one.
 */
export function TriggerBindableControl({
  bindable,
  label,
  value,
  onChange,
  fixed,
}: {
  /** The schema allows a trigger binding here. */
  bindable: boolean;
  label: string;
  value: unknown;
  onChange: (next: unknown) => void;
  /** The control for a fixed value. It never receives a binding. */
  fixed: (value: unknown, onChange: (next: unknown) => void) => ReactNode;
}) {
  const fields = useTriggerFields();
  const bound = triggerBindingPath(value);
  if (bound === null && (!bindable || fields.length === 0)) {
    return <>{fixed(value, onChange)}</>;
  }
  return (
    <div className="min-w-0 space-y-1.5">
      <SourceToggle
        label={label}
        bound={bound !== null}
        onFixed={() => onChange(undefined)}
        onTrigger={() => onChange(triggerBinding(fields[0] ?? ""))}
      />
      {bound !== null ? (
        <TriggerFieldSelect
          label={label}
          fields={fields}
          value={bound}
          onChange={(path) => onChange(triggerBinding(path))}
        />
      ) : (
        fixed(value, onChange)
      )}
    </div>
  );
}

function SourceToggle({
  label,
  bound,
  onFixed,
  onTrigger,
}: {
  label: string;
  bound: boolean;
  onFixed: () => void;
  onTrigger: () => void;
}) {
  const { t: i18nT } = useI18n();
  const options = [
    { key: "fixed", text: i18nT("Fixed value"), active: !bound, select: onFixed },
    { key: "trigger", text: i18nT("From trigger"), active: bound, select: onTrigger },
  ];
  return (
    <div
      role="radiogroup"
      aria-label={i18nT("Where {value0} comes from", { value0: label })}
      className="inline-flex rounded-md border border-border bg-muted/40 p-0.5"
    >
      {options.map((option) => (
        <button
          key={option.key}
          type="button"
          role="radio"
          aria-checked={option.active}
          onClick={() => {
            if (!option.active) option.select();
          }}
          className={cn(
            "rounded px-2 py-0.5 text-caption font-medium transition-colors",
            option.active
              ? "bg-background text-foreground shadow-sm"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {option.text}
        </button>
      ))}
    </div>
  );
}

/** Chooses a declared payload field. With nothing declared, the field is typed. */
export function TriggerFieldSelect({
  label,
  fields,
  value,
  onChange,
}: {
  label: string;
  fields: string[];
  value: string;
  onChange: (path: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const ariaLabel = i18nT("Trigger field for {value0}", { value0: label });
  if (fields.length === 0) {
    return (
      <Input
        aria-label={ariaLabel}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={i18nT("Trigger field name")}
        className="h-8 text-xs"
      />
    );
  }
  const options = fields.includes(value) || !value ? fields : [value, ...fields];
  return (
    <select
      aria-label={ariaLabel}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className={COMPACT_SELECT_CLASS}
    >
      {options.map((field) => (
        <option key={field} value={field}>
          {fields.includes(field)
            ? field
            : i18nT("{value0} (not in the trigger's fields)", { value0: field })}
        </option>
      ))}
    </select>
  );
}
