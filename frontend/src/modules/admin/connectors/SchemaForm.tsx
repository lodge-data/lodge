/**
 * Minimal JSON Schema renderer for the constrained subset that backend
 * `ConfigSpec` declarations are allowed to use. Mirrors the schema
 * subset documented in `backend/core/connectors/sources/spec.py`.
 */

import { useCallback, useMemo } from "react";
import type { ConnectorSchema, SchemaFormValue } from "@/api/types";
import {
  parseRequestSlicingFeature,
  requestSlicingAdvancedFields,
} from "./connectorFeatures";
import { RequestSlicingPlanPanel } from "./RequestSlicingPlanPanel";
import { FieldGrid, FormSection } from "./schemaForm/FieldGrid";
import { isEmptyFormValue } from "./schemaForm/schemaUtils";
import type {
  PropertyEntry,
  SchemaFormDataTableOption,
} from "./schemaForm/types";
import { useI18n } from "@/lib/i18n";

interface SchemaFormProps {
  schema: ConnectorSchema;
  value: SchemaFormValue;
  onChange: (next: SchemaFormValue) => void;
  errors?: Record<string, string>;
  features?: Record<string, unknown>;
  datatableOptions?: SchemaFormDataTableOption[];
  datatablesLoading?: boolean;
  hiddenFields?: ReadonlySet<string>;
  /** Used to disambiguate field IDs when multiple SchemaForms render
   *  in the same dialog (e.g. config + credentials side by side). */
  idPrefix: string;
}

const EMPTY_HIDDEN_FIELDS = new Set<string>();

export type { SchemaFormDataTableOption };

/**
 * Top-level form. Walks `schema.properties`, renders each field, and
 * propagates changes back to the parent via `onChange`. Empty values
 * are stripped from the output object so the backend can apply its
 * own defaults via the source's `__init__`.
 */
export function SchemaForm({
  schema,
  value,
  onChange,
  errors = {},
  features,
  datatableOptions = [],
  datatablesLoading = false,
  hiddenFields = EMPTY_HIDDEN_FIELDS,
  idPrefix,
}: SchemaFormProps) {
  const { t: i18nT } = useI18n();
  const properties = schema.properties ?? {};
  const required = useMemo(
    () => new Set(schema.required ?? []),
    [schema.required],
  );
  const requestSlicing = useMemo(
    () => parseRequestSlicingFeature(features),
    [features],
  );

  const propertyEntries = Object.entries(properties).filter(
    ([key]) => !hiddenFields.has(key),
  ) as PropertyEntry[];

  const handleFieldChange = useCallback(
    (key: string, next: unknown) => {
      const updated = { ...value };
      if (isEmptyFormValue(next)) {
        delete updated[key];
      } else {
        updated[key] = next;
      }
      onChange(updated);
    },
    [value, onChange],
  );

  if (propertyEntries.length === 0) {
    return null;
  }

  if (requestSlicing) {
    const advancedFields = requestSlicingAdvancedFields(requestSlicing);
    const streamEntry = propertyEntries.find(
      ([key]) => key === requestSlicing.stream_field,
    );
    const filterEntries = propertyEntries.filter(
      ([key]) =>
        key !== requestSlicing.stream_field && !advancedFields.has(key),
    );
    const slicingEntries = propertyEntries.filter(([key]) =>
      advancedFields.has(key),
    );

    return (
      <div className="space-y-4">
        {streamEntry && (
          <FormSection title={i18nT("Streams")}>
            <FieldGrid
              entries={[streamEntry]}
              value={value}
              onChange={handleFieldChange}
              errors={errors}
              required={required}
              idPrefix={idPrefix}
              hideLabels
              datatableOptions={datatableOptions}
              datatablesLoading={datatablesLoading}
            />
          </FormSection>
        )}
        {filterEntries.length > 0 && (
          <FormSection title={i18nT("Filters")}>
            <FieldGrid
              entries={filterEntries}
              value={value}
              onChange={handleFieldChange}
              errors={errors}
              required={required}
              idPrefix={idPrefix}
              datatableOptions={datatableOptions}
              datatablesLoading={datatablesLoading}
            />
          </FormSection>
        )}
        <FormSection title={i18nT("Planner")}>
          <RequestSlicingPlanPanel feature={requestSlicing} value={value} />
        </FormSection>
        {slicingEntries.length > 0 && (
          <details className="border-t border-border pt-3" open>
            <summary className="cursor-pointer text-xs font-semibold text-foreground">
              {i18nT("Request slicing")}
            </summary>
            <div className="mt-2">
              <FieldGrid
                entries={slicingEntries}
                value={value}
                onChange={handleFieldChange}
                errors={errors}
                required={required}
                idPrefix={idPrefix}
                datatableOptions={datatableOptions}
                datatablesLoading={datatablesLoading}
              />
            </div>
          </details>
        )}
      </div>
    );
  }

  return (
    <FieldGrid
      entries={propertyEntries}
      value={value}
      onChange={handleFieldChange}
      errors={errors}
      required={required}
      idPrefix={idPrefix}
      datatableOptions={datatableOptions}
      datatablesLoading={datatablesLoading}
    />
  );
}
