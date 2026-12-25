/**
 * WHEN entities of this type are valid.
 *
 * The geography editor beside it says where an entity is; this says when it
 * holds. Two of the type's own ``date`` properties, either alone: an alert
 * with an onset and an expiry, a company with a founding date and no end. The
 * window lands on every entity and the map's replay clock hides the entity,
 * its mark and its zone, at an instant outside it.
 *
 * ``date`` and ``string`` properties are both offered, matching the backend
 * validator: nothing coerces a date value, and an ingested ISO timestamp
 * lands as a string, so the parse is the real gate either way. Values must be
 * ISO 8601; one that does not parse leaves that side unbounded.
 */

import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import type { OntologyProperty, TimeBinding } from "./schemaApi";

interface TimeBindingEditorProps {
  /** Draft properties of the type being edited. */
  properties: OntologyProperty[];
  value: TimeBinding;
  onChange: (value: TimeBinding) => void;
}

const UNSET = "";

const TIME_PROPERTY_TYPES = new Set(["date", "string"]);

function dateProperties(properties: OntologyProperty[]): string[] {
  return properties
    .filter((property) => TIME_PROPERTY_TYPES.has(property.type))
    .map((property) => property.name.trim())
    .filter(Boolean);
}

export function TimeBindingEditor({
  properties,
  value,
  onChange,
}: TimeBindingEditorProps) {
  const { t } = useI18n();
  const dates = dateProperties(properties);
  const from = value.valid_from_property ?? UNSET;
  const to = value.valid_to_property ?? UNSET;

  const update = (key: keyof TimeBinding, next: string) => {
    const binding: TimeBinding = { ...value };
    if (next === UNSET) delete binding[key];
    else binding[key] = next;
    onChange(binding);
  };

  if (dates.length === 0) {
    return (
      <p className="text-[11px] text-muted-foreground">
        {t(
          defineText(
            "Add a date or text detail to say when items of this kind are valid.",
          ),
        )}
      </p>
    );
  }

  return (
    <div className="space-y-2">
      {(
        [
          ["valid_from_property", defineSourceText("Valid from"), from],
          ["valid_to_property", defineSourceText("Valid until"), to],
        ] as const
      ).map(([key, label, current]) => (
        <label key={key} className="flex items-center gap-2 text-[11px]">
          <span className="w-20 shrink-0 text-muted-foreground">
            {t(label)}
          </span>
          <select
            data-testid={`time-binding-${key}`}
            className="h-7 flex-1 rounded border border-border bg-background px-1 text-[11px]"
            value={current}
            onChange={(event) => update(key, event.target.value)}
          >
            <option value={UNSET}>{t(defineText("Unbounded"))}</option>
            {dates.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
      ))}
      <p className="text-[11px] text-muted-foreground">
        {from || to
          ? t(
              defineText(
                "The map's replay clock hides items of this kind outside this time window.",
              ),
            )
          : t(defineText("Timeless: the replay clock never hides these."))}
      </p>
    </div>
  );
}
