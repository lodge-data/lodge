import { useFieldSuggestions } from "./fieldSuggestions";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { ScalarValues } from "./ScalarValues";
import { PathEditor } from "./PathEditor";
import { cn } from "@/lib/utils";
import type { Predicate } from "./api";
import { fieldClass } from "@/components/ui/field";

/** One condition read as a sentence: field, comparison, value. */
export function PredicateEditor({
  value,
  onChange,
  claim = false,
  plain = false,
}: {
  value: Predicate;
  onChange: (value: Predicate) => void;
  claim?: boolean;
  plain?: boolean;
}) {
  const fields = useFieldSuggestions();
  const property = fields.properties.find(
    (item) => item.id === value.path.at(-1),
  );
  return (
    <div className="flex min-w-0 flex-wrap items-start gap-2">
      <PathEditor
        claim={claim}
        label={claim ? i18nT("Claim name") : i18nT("Condition property")}
        record={!claim && !plain}
        value={value.path}
        onChange={(path) => onChange({ ...value, path })}
      />
      <select
        className={cn(fieldClass, "w-auto")}
        aria-label={i18nT("Condition comparison")}
        value={value.operator}
        onChange={(e) =>
          onChange({
            ...value,
            operator: e.target.value as Predicate["operator"],
            values: e.target.value === "exists" ? [] : value.values,
          })
        }
      >
        <option value="equals">{i18nT("Equals")}</option>
        <option value="in">{i18nT("Is one of")}</option>
        <option value="not_in">{i18nT("Is not one of")}</option>
        <option value="exists">{i18nT("Has a value")}</option>
      </select>
      {value.operator !== "exists" && (
        <div className="flex min-w-48 flex-1">
          <ScalarValues
            suggestions={claim ? [] : property?.values}
            single={value.operator === "equals"}
            values={value.values}
            onChange={(values) => onChange({ ...value, values })}
          />
        </div>
      )}
    </div>
  );
}
