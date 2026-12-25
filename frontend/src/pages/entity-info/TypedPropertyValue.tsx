import { PropertiesList } from "@/modules/asset-info/PropertiesList";
import { useI18n } from "@/lib/i18n";

import {
  storedValueProblem,
  type TypeSchema,
  type ValueProblem,
} from "./propertySchema";
import { recordIdOf } from "./recordReference";
import { RecordReferenceValue } from "./RecordReferenceValue";
import { TemporalPropertyValue } from "./TemporalPropertyValue";
import { ValueFlag } from "./ValueFlag";
import type { DatedHistories } from "./useDatedHistories";

/**
 * One profile value, read through its type's declaration: time-varying values
 * show their dated history, and a stored value that does not match its
 * declared type carries a flag. A value that holds a record id links to that
 * record. The edit control beside the row fixes or rewrites it.
 */
export function TypedPropertyValue({
  entityId,
  name,
  value,
  schema,
  histories,
  onSaved,
}: {
  entityId: string;
  name: string;
  value: unknown;
  schema: TypeSchema | null;
  histories: DatedHistories;
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const problemText: Record<ValueProblem, string> = {
    number_as_text: i18nT("a number saved as text"),
    not_number: i18nT("not a number"),
    not_whole: i18nT("not a whole number"),
    not_boolean: i18nT("not true or false"),
    not_date: i18nT("not an ISO date"),
    not_url: i18nT("not an http or https link"),
    not_enum: i18nT("not one of the allowed values"),
    not_geometry: i18nT("not a WKT geometry"),
    not_text: i18nT("not text"),
  };
  if (schema?.temporal.has(name)) {
    return (
      <TemporalPropertyValue
        entityId={entityId}
        property={name}
        storedValue={value}
        histories={histories}
        onSaved={onSaved}
      />
    );
  }
  const definition = schema?.properties.get(name);
  const problem = definition ? storedValueProblem(definition, value) : null;
  const recordId = recordIdOf(value);
  const shown = recordId ? (
    <RecordReferenceValue id={recordId} />
  ) : (
    <PropertiesList value={value} />
  );
  if (!definition || !problem) return shown;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
      {shown}
      <ValueFlag
        label={i18nT("wrong type")}
        tip={i18nT(
          "Declared {type}, but this stored value is {problem}. Edit it to save a valid value.",
          { type: definition.type, problem: problemText[problem] },
        )}
        testId="property-type-mismatch"
      />
    </div>
  );
}
