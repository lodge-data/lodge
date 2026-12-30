import { Field, fieldClass } from "@/components/ui/field";
import { useI18n } from "@/lib/i18n";
import { humanizeProperty } from "@/modules/entity-timeseries/entityTimelineUtils";
import type { DeclaredProperty } from "@/pages/entity-info/propertySchema";
import { fieldProblem, type FieldDraft } from "./newItemModel";

/** One detail of a new item, with the control its declared type calls for. */
export function NewItemField({
  property,
  draft,
  dated,
  onChange,
}: {
  property: DeclaredProperty;
  draft: FieldDraft;
  /** The detail changes over time, so its value needs a start date. */
  dated: boolean;
  onChange: (draft: FieldDraft) => void;
}) {
  const { t: i18nT } = useI18n();
  const name = humanizeProperty(property.name);
  const setValue = (value: string) => onChange({ ...draft, value });
  const problem = fieldProblem(property, draft.value);
  const help =
    problem === "json"
      ? i18nT("This is not valid JSON.")
      : problem === "place"
        ? i18nT("Latitude goes from -90 to 90 and longitude from -180 to 180.")
        : undefined;
  const control = {
    value: draft.value,
    className: fieldClass,
    "aria-label": name,
    required: property.required,
    "aria-invalid": Boolean(help) || undefined,
  };
  const choices =
    property.type === "boolean"
      ? [
          { value: "true", label: i18nT("Yes") },
          { value: "false", label: i18nT("No") },
        ]
      : property.type === "enum"
        ? (property.enum_values ?? []).map((value) => ({ value, label: value }))
        : null;
  const wide = dated || property.type === "json";
  return (
    <div className={wide ? "sm:col-span-2" : undefined}>
      <Field label={property.required ? `${name} *` : name} help={help}>
        <span className="flex min-w-0 gap-2">
          {choices ? (
            <select {...control} onChange={(event) => setValue(event.target.value)}>
              <option value="">{i18nT("Not set")}</option>
              {choices.map((choice) => (
                <option key={choice.value} value={choice.value}>
                  {choice.label}
                </option>
              ))}
            </select>
          ) : property.type === "json" ? (
            <textarea
              {...control}
              rows={3}
              className={`${fieldClass} h-auto resize-y py-1.5 font-mono`}
              onChange={(event) => setValue(event.target.value)}
            />
          ) : (
            <input
              {...control}
              type={
                property.type === "number"
                  ? "number"
                  : property.type === "date"
                    ? "date"
                    : property.type === "url"
                      ? "url"
                      : "text"
              }
              step={
                property.type === "number"
                  ? property.integer
                    ? 1
                    : "any"
                  : undefined
              }
              placeholder={
                property.type === "geometry"
                  ? i18nT("Latitude, longitude")
                  : undefined
              }
              onChange={(event) => setValue(event.target.value)}
            />
          )}
          {dated ? (
            <span className="flex shrink-0 items-center gap-2 text-caption text-muted-foreground">
              {i18nT("Since")}
              <input
                type="date"
                aria-label={i18nT("{name} since", { name })}
                className={fieldClass}
                required={Boolean(draft.value.trim())}
                value={draft.since}
                onChange={(event) =>
                  onChange({ ...draft, since: event.target.value })
                }
              />
            </span>
          ) : null}
        </span>
      </Field>
    </div>
  );
}
