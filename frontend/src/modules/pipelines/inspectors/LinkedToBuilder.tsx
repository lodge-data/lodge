import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

import type { OntologyVocabulary } from "./OntologyConfigPickers";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

const DIRECTIONS = [
  { value: "either", label: defineText("Either way") },
  { value: "outgoing", label: defineText("Outgoing") },
  { value: "incoming", label: defineText("Incoming") },
] as const;

export function LinkedToBuilderFields({
  value,
  onChange,
  vocabulary,
  renderObjectState,
}: {
  value: unknown;
  onChange: (next: unknown) => void;
  vocabulary: OntologyVocabulary | null;
  renderObjectState: (props: {
    value: Record<string, unknown> | undefined;
    onChange: (next: unknown) => void;
    entityType: string | undefined;
  }) => ReactNode;
}) {
  const { t: i18nT } = useI18n();
  const record =
    value && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : {};
  const relationshipType =
    typeof record.relationship_type === "string"
      ? record.relationship_type
      : "";
  const targetEntityType =
    typeof record.target_entity_type === "string"
      ? record.target_entity_type
      : "";
  const direction =
    typeof record.direction === "string" ? record.direction : "either";
  const targetObjectState =
    record.target_object_state &&
    typeof record.target_object_state === "object" &&
    !Array.isArray(record.target_object_state)
      ? (record.target_object_state as Record<string, unknown>)
      : undefined;

  function commit(patch: Record<string, unknown>) {
    const next = {
      relationship_type: relationshipType,
      target_entity_type: targetEntityType,
      direction,
      target_object_state: targetObjectState,
      ...patch,
    };
    const active = next.relationship_type || next.target_entity_type;
    if (!active) {
      onChange(undefined);
      return;
    }
    const cleaned: Record<string, unknown> = { direction: next.direction };
    if (next.relationship_type) {
      cleaned.relationship_type = next.relationship_type;
    }
    if (next.target_entity_type) {
      cleaned.target_entity_type = next.target_entity_type;
    }
    if (next.target_object_state) {
      cleaned.target_object_state = next.target_object_state;
    }
    onChange(cleaned);
  }

  return (
    <div className="space-y-2 rounded-md border border-border/70 bg-muted/20 p-2.5">
      <OptionSelect
        value={relationshipType}
        onChange={(next) => commit({ relationship_type: next })}
        options={(vocabulary?.relationshipTypes ?? []).map((type) => ({
          name: type.name,
          label: type.display_name || type.name,
        }))}
        placeholder={i18nT("Any relationship")}
      />
      <OptionSelect
        value={targetEntityType}
        onChange={(next) => commit({ target_entity_type: next })}
        options={(vocabulary?.entityTypes ?? []).map((type) => ({
          name: type.name,
          label: type.display_name || type.name,
        }))}
        placeholder={i18nT("Linked to any entity type")}
      />
      <div className="inline-flex w-full rounded-lg border border-border bg-muted/40 p-0.5">
        {DIRECTIONS.map((option) => (
          <button
            key={option.value}
            type="button"
            onClick={() => commit({ direction: option.value })}
            className={cn(
              "flex-1 rounded-md px-2 py-1 text-caption font-medium transition-colors",
              option.value === direction
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {i18nT(option.label)}
          </button>
        ))}
      </div>
      {relationshipType || targetEntityType ? (
        <div className="space-y-1">
          <div className="text-caption font-medium text-muted-foreground">
            {i18nT("Linked object state (optional)")}
          </div>
          {renderObjectState({
            value: targetObjectState,
            onChange: (next) => commit({ target_object_state: next }),
            entityType: targetEntityType || undefined,
          })}
        </div>
      ) : null}
      {relationshipType || targetEntityType ? (
        <button
          type="button"
          onClick={() => onChange(undefined)}
          className="text-caption text-muted-foreground underline-offset-2 hover:underline"
        >
          {i18nT("Clear link condition")}
        </button>
      ) : null}
    </div>
  );
}

function OptionSelect({
  value,
  onChange,
  options,
  placeholder,
}: {
  value: string;
  onChange: (next: string) => void;
  options: { name: string; label: LocalizedText }[];
  placeholder: LocalizedText;
}) {
  const { t: i18nT } = useI18n();
  return (
    <select
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm outline-none transition-[color,box-shadow] focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/30"
    >
      <option value="">{i18nT(placeholder)}</option>
      {options.map((option) => (
        <option key={option.name} value={option.name}>
          {i18nT(option.label)}
        </option>
      ))}
    </select>
  );
}
