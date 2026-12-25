import { useMemo } from "react";
import { IconX } from "@tabler/icons-react";

import { useOntologyVocabulary } from "./ontologyVocabulary";
import { OptionSelect } from "./OptionSelect";
import { useI18n } from "@/lib/i18n";

export function EntityTypesMultiPicker({
  projectId,
  value,
  onChange,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const vocabulary = useOntologyVocabulary(projectId);
  const selected = useMemo(
    () =>
      Array.isArray(value)
        ? value.filter((item): item is string => typeof item === "string")
        : [],
    [value],
  );
  const options = (vocabulary?.entityTypes ?? []).map((type) => ({
    name: type.name,
    label: type.display_name || type.name,
  }));

  function toggle(name: string) {
    const next = selected.includes(name)
      ? selected.filter((item) => item !== name)
      : [...selected, name];
    onChange(next.length > 0 ? next : undefined);
  }

  return (
    <div className="space-y-1.5">
      {selected.length > 0 ? (
        <div className="flex flex-wrap gap-1">
          {selected.map((name) => (
            <span
              key={name}
              className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/50 px-2 py-0.5 text-caption"
            >
              {options.find((option) => option.name === name)?.label ?? name}
              <button
                type="button"
                aria-label={i18nT("Remove {value0}", { value0: name })}
                onClick={() => toggle(name)}
                className="text-muted-foreground hover:text-foreground"
              >
                <IconX className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      ) : (
        <div className="text-caption text-muted-foreground">
          {i18nT("Every entity type (add one or more to narrow)")}
        </div>
      )}
      <div className="max-h-44 space-y-0.5 overflow-y-auto rounded-md border border-border/70 p-1.5">
        {options.map((option) => (
          <label
            key={option.name}
            className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-xs hover:bg-surface-hover"
          >
            <input
              type="checkbox"
              checked={selected.includes(option.name)}
              onChange={() => toggle(option.name)}
              className="h-3.5 w-3.5 accent-primary"
            />
            <span className="truncate">{option.label}</span>
          </label>
        ))}
        {options.length === 0 ? (
          <div className="px-1.5 py-1 text-caption text-muted-foreground">
            {i18nT("Loading types…")}
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function EntityTypePicker({
  projectId,
  value,
  onChange,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const vocabulary = useOntologyVocabulary(projectId);
  const options = useMemo(
    () =>
      (vocabulary?.entityTypes ?? []).map((type) => ({
        name: type.name,
        label: type.display_name || type.name,
      })),
    [vocabulary],
  );
  return (
    <OptionSelect
      value={typeof value === "string" ? value : ""}
      onChange={(next) => onChange(next || undefined)}
      options={options}
      placeholder={i18nT("Any entity type")}
    />
  );
}
