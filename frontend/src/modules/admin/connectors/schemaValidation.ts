/**
 * Schema validation helper for the AddConnectorDialog form.
 *
 * Lives in its own file because Vite's React fast-refresh requires
 * component modules to export only components — pulling the
 * validator into a separate non-component module unblocks HMR.
 *
 * The backend re-validates every submission via the source's
 * `ConfigSpec` so this client-side validator is purely a UX
 * affordance: it surfaces required-field misses before the round
 * trip and lets the form highlight individual fields. The
 * authoritative validation lives in `Source.__init__` on the
 * backend.
 */

import type {
  ConnectorFieldSchema,
  ConnectorSchema,
  SchemaFormValue,
} from "@/api/types";
import { triggerBindingPath } from "@/modules/pipelines/inspectors/inspectorConfigFields";

function normalizeFieldValue(
  fieldSchema: ConnectorFieldSchema,
  fieldValue: unknown,
): unknown {
  if (fieldValue === undefined || fieldValue === null) return fieldValue;

  if (
    fieldSchema.type === "string" &&
    fieldSchema.enum &&
    typeof fieldValue !== "string"
  ) {
    const coerced = String(fieldValue);
    if (fieldSchema.enum.includes(coerced)) return coerced;
  }

  if (
    fieldSchema.type === "object" &&
    fieldSchema.properties &&
    typeof fieldValue === "object" &&
    !Array.isArray(fieldValue)
  ) {
    return normalizeSchema(
      {
        type: "object",
        properties: fieldSchema.properties,
        required: fieldSchema.required,
      },
      fieldValue as SchemaFormValue,
    );
  }

  return fieldValue;
}

export function normalizeSchema(
  schema: ConnectorSchema,
  value: SchemaFormValue,
): SchemaFormValue {
  const properties = schema.properties ?? {};
  const normalized = { ...value };

  for (const [key, fieldSchema] of Object.entries(properties)) {
    if (!(key in normalized)) continue;
    normalized[key] = normalizeFieldValue(fieldSchema, normalized[key]);
  }

  return normalized;
}

export function materializeSchemaDefaults(
  schema: ConnectorSchema,
  value: SchemaFormValue,
): SchemaFormValue {
  const properties = schema.properties ?? {};
  const normalized = normalizeSchema(schema, value);

  for (const [key, fieldSchema] of Object.entries(properties)) {
    if (key in normalized || fieldSchema.default === undefined) continue;
    normalized[key] = normalizeFieldValue(fieldSchema, fieldSchema.default);
  }

  return normalized;
}

/**
 * Walk a `ConnectorSchema` and validate the current form value.
 *
 * Returns a `path -> message` map keyed by top-level field names
 * (the schema only allows one level of nesting, so dotted paths
 * aren't necessary). An empty object means valid.
 */
export function validateSchema(
  schema: ConnectorSchema,
  value: SchemaFormValue,
): Record<string, string> {
  const errors: Record<string, string> = {};

  const required = schema.required ?? [];
  for (const key of required) {
    const v = value[key];
    if (v === undefined || v === null || v === "") {
      errors[key] = "Required";
      continue;
    }
    if (Array.isArray(v) && v.length === 0) {
      errors[key] = "Required";
    }
  }

  const properties = schema.properties ?? {};
  for (const [key, fieldSchema] of Object.entries(properties)) {
    const fieldValue = value[key];
    if (fieldValue === undefined || fieldValue === null) continue;
    // A binding to the trigger's payload is resolved when the run starts;
    // the server checks it against the trigger's declared fields.
    if (triggerBindingPath(fieldValue) !== null) continue;

    if (fieldSchema.type === "string") {
      if (typeof fieldValue !== "string") {
        errors[key] = "Must be a string";
      } else {
        if (
          fieldSchema.minLength !== undefined &&
          fieldValue.length < fieldSchema.minLength
        ) {
          errors[key] = `Must be at least ${fieldSchema.minLength} characters`;
        }
        if (
          fieldSchema.maxLength !== undefined &&
          fieldValue.length > fieldSchema.maxLength
        ) {
          errors[key] = `Must be at most ${fieldSchema.maxLength} characters`;
        }
        if (
          fieldSchema.enum &&
          fieldSchema.enum.length > 0 &&
          !fieldSchema.enum.includes(fieldValue)
        ) {
          errors[key] = `Must be one of ${fieldSchema.enum.join(", ")}`;
        }
      }
    } else if (
      fieldSchema.type === "integer" ||
      fieldSchema.type === "number"
    ) {
      if (typeof fieldValue !== "number" || Number.isNaN(fieldValue)) {
        errors[key] = "Must be a number";
      } else {
        if (
          fieldSchema.minimum !== undefined &&
          fieldValue < fieldSchema.minimum
        ) {
          errors[key] = `Must be at least ${fieldSchema.minimum}`;
        }
        if (
          fieldSchema.maximum !== undefined &&
          fieldValue > fieldSchema.maximum
        ) {
          errors[key] = `Must be at most ${fieldSchema.maximum}`;
        }
      }
    } else if (fieldSchema.type === "array") {
      if (!Array.isArray(fieldValue)) {
        errors[key] = "Must be a list";
      } else if (
        fieldSchema.items?.enum &&
        fieldValue.some(
          (item) =>
            triggerBindingPath(item) === null &&
            (typeof item !== "string" ||
              !fieldSchema.items?.enum?.includes(item)),
        )
      ) {
        errors[key] = `Must contain only ${fieldSchema.items.enum.join(", ")}`;
      }
    }
  }

  return errors;
}
