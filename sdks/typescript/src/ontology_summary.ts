import type * as Types from "./ontology_types.js";
import { transitionsRequest } from "./ontology_transitions.js";

type Invalid = (message: string) => never;

const SUMMARY_VALUE_FIELDS = [
  "count",
  "numeric_count",
  "sum",
  "mean",
  "min",
  "max",
  "first",
  "last",
  "source_ref_ids",
];

const SUMMARY_PROJECTION_MEASURES = [
  "entity_count",
  "window_entity_count",
  "group_count",
  "observation_count",
  "group_change_count",
];

function summaryOptions(
  value: unknown,
  method: string,
  allowed: readonly string[],
  fail: Invalid,
): Record<string, unknown> {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value)) {
    fail(`${method} options must be an object.`);
  }
  const known = new Set(allowed);
  const result = value as Record<string, unknown>;
  for (const key of Object.keys(result)) {
    if (!known.has(key)) fail(`Unknown ${method} option: ${key}`);
  }
  return result;
}

function summaryText(value: unknown, name: string, fail: Invalid): string | undefined {
  if (value == null || value === "") return undefined;
  if (typeof value !== "string") fail(`${name} must be a string.`);
  return value;
}

function summaryStrings(value: unknown, name: string, fail: Invalid): string[] {
  if (value == null) return [];
  if (!Array.isArray(value)) fail(`${name} must be a list of strings.`);
  return value.map((item) => {
    if (typeof item !== "string" || !item) {
      fail(`Each ${name} value must be a non-empty string.`);
    }
    return item;
  });
}

function summaryBool(
  value: unknown,
  name: string,
  fail: Invalid,
): boolean | undefined {
  if (value == null) return undefined;
  if (typeof value !== "boolean") fail(`${name} must be a boolean.`);
  return value;
}

function summaryIsoDate(value: unknown, name: string, fail: Invalid): string {
  const date = summaryText(value, name, fail);
  if (!date || !Number.isFinite(Date.parse(date))) {
    fail(`${name} must be an ISO 8601 date.`);
  }
  return date;
}

function summaryValueFields(
  value: unknown,
  fail: Invalid,
): string[] {
  const fields = summaryStrings(value, "valueFields", fail);
  if (
    !fields.length ||
    fields.some((field) => !SUMMARY_VALUE_FIELDS.includes(field))
  ) {
    fail("valueFields contains an unsupported summary field.");
  }
  return fields;
}

export function historySummaryRequest(
  value: Types.SnapshotBatchOptions["historySummary"],
  fail: Invalid,
): {
  end: string;
  body: Record<string, unknown>;
} {
  const summary = summaryOptions(
    value,
    "historySummary",
    [
      "start",
      "end",
      "anchorProperty",
      "groupBy",
      "timestampMode",
      "includeSourceRefs",
      "wireFormat",
      "valueFields",
      "windows",
      "projection",
    ],
    fail,
  );
  const anchor = summaryText(summary.anchorProperty, "anchorProperty", fail);
  if (!anchor) fail("anchorProperty is required.");
  const timestampMode = summary.timestampMode;
  if (
    timestampMode != null &&
    (typeof timestampMode !== "string" ||
      !["all", "bounds", "none"].includes(timestampMode))
  ) {
    fail("timestampMode must be all, bounds, or none.");
  }
  if (
    summary.wireFormat != null &&
    (typeof summary.wireFormat !== "string" ||
      !["objects", "compact"].includes(summary.wireFormat))
  ) {
    fail("wireFormat must be objects or compact.");
  }
  const end = summaryIsoDate(summary.end, "end", fail);
  const windows =
    summary.windows == null
      ? []
      : (() => {
          if (!Array.isArray(summary.windows)) fail("windows must be an array.");
          return summary.windows.map((raw, index) => {
            const window = summaryOptions(
              raw,
              `windows[${index}]`,
              ["key", "start", "end"],
              fail,
            );
            const key = summaryText(window.key, `windows[${index}].key`, fail);
            if (!key) fail(`windows[${index}].key is required.`);
            return {
              key,
              start: summaryIsoDate(window.start, `windows[${index}].start`, fail),
              end: summaryIsoDate(window.end, `windows[${index}].end`, fail),
            };
          });
        })();
  const projection =
    summary.projection == null
      ? undefined
      : (() => {
          const projection = summaryOptions(
            summary.projection,
            "projection",
            ["measures", "transitions"],
            fail,
          );
          const measures = summaryStrings(
            projection.measures,
            "projection.measures",
            fail,
          );
          if (!measures.length && projection.transitions == null) {
            fail("projection requires measures or transitions.");
          }
          if (measures.some((measure) => !SUMMARY_PROJECTION_MEASURES.includes(measure))) {
            fail("projection.measures contains an unsupported measure.");
          }
          if (new Set(measures).size !== measures.length) {
            fail("projection.measures must be unique.");
          }
          return {
            measures,
            ...(projection.transitions == null
              ? {}
              : { transitions: transitionsRequest(projection.transitions, fail) }),
          };
        })();
  return {
    end,
    body: {
      start: summaryIsoDate(summary.start, "start", fail),
      end,
      anchor_property: anchor,
      group_by:
        summary.groupBy == null
          ? []
          : summaryStrings(summary.groupBy, "groupBy", fail),
      ...(timestampMode == null ? {} : { timestamp_mode: timestampMode }),
      ...(summary.includeSourceRefs == null
        ? {}
        : {
            include_source_refs: summaryBool(
              summary.includeSourceRefs,
              "includeSourceRefs",
              fail,
            ),
          }),
      // "compact" is the public name of the densest wire the SDK can decode;
      // servers that predate it still answer the explicit "compact" request.
      ...(summary.wireFormat == null
        ? {}
        : {
            wire_format:
              summary.wireFormat === "compact" ? "columnar" : summary.wireFormat,
          }),
      ...(summary.valueFields == null
        ? {}
        : { value_fields: summaryValueFields(summary.valueFields, fail) }),
      ...(windows.length ? { windows } : {}),
      ...(projection == null ? {} : { projection }),
    },
  };
}

function compactStringList(
  value: unknown,
  name: string,
  fail: Invalid,
): string[] {
  if (!Array.isArray(value)) fail(`${name} must be a list of strings.`);
  return value.map((item) => {
    if (typeof item !== "string" || !item) {
      fail(`Each ${name} value must be a non-empty string.`);
    }
    return item;
  });
}

function compactNumber(value: unknown, name: string, fail: Invalid): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    fail(`${name} must be a finite number.`);
  }
  return value;
}

function compactCount(value: unknown, name: string, fail: Invalid): number {
  const result = compactNumber(value, name, fail);
  if (!Number.isInteger(result) || result < 0) {
    fail(`${name} must be a non-negative integer.`);
  }
  return result;
}

function compactNullableNumber(
  value: unknown,
  name: string,
  fail: Invalid,
): number | null {
  return value == null ? null : compactNumber(value, name, fail);
}

export function summaryDecoder(
  result: Record<string, unknown>,
  fail: Invalid,
): (value: unknown) => Types.TimeSeriesSummary[] {
  if (result.summary_format == null) {
    return (value) =>
      (Array.isArray(value) ? value : []) as Types.TimeSeriesSummary[];
  }
  const format = result.summary_format;
  if (!format || typeof format !== "object" || Array.isArray(format)) {
    fail("Malformed compact ontology summary schema.");
  }
  const schema = format as Record<string, unknown>;
  if (schema.version === 3) return columnarSummaryDecoder(schema, fail);
  if (schema.version !== 1 && schema.version !== 2) {
    fail("Unsupported ontology summary wire format.");
  }
  const groupNames = compactStringList(
    schema.group_by,
    "summary_format.group_by",
    fail,
  );
  const propertyNames = compactStringList(
    schema.property_names,
    "summary_format.property_names",
    fail,
  );
  const valueFields = compactStringList(
    schema.value_fields,
    "summary_format.value_fields",
    fail,
  );
  const timestamps = compactStringList(
    schema.timestamps,
    "summary_format.timestamps",
    fail,
  );
  const windows =
    schema.version === 2
      ? compactStringList(schema.windows, "summary_format.windows", fail)
      : [];
  if (
    !valueFields.length ||
    valueFields.some((field) => !SUMMARY_VALUE_FIELDS.includes(field)) ||
    new Set(groupNames).size !== groupNames.length ||
    new Set(propertyNames).size !== propertyNames.length ||
    new Set(valueFields).size !== valueFields.length
  ) {
    fail("Malformed compact ontology summary schema.");
  }

  return (value) => {
    if (!Array.isArray(value)) return [];
    return value.map((rawSummary) => {
      const offset = schema.version === 2 ? 1 : 0;
      if (!Array.isArray(rawSummary) || rawSummary.length !== 4 + offset) {
        fail("Malformed compact ontology summary.");
      }
      const windowIndex = offset ? rawSummary[0] : null;
      const groupValues = rawSummary[offset];
      const timestampIndexes = rawSummary[offset + 2];
      const propertyValues = rawSummary[offset + 3];
      if (
        !Array.isArray(groupValues) ||
        !Array.isArray(timestampIndexes) ||
        !Array.isArray(propertyValues) ||
        groupValues.length !== groupNames.length ||
        propertyValues.length !== propertyNames.length
      ) {
        fail("Malformed compact ontology summary arrays.");
      }
      if (
        offset &&
        (!Number.isInteger(windowIndex) ||
          Number(windowIndex) < 0 ||
          Number(windowIndex) >= windows.length)
      ) {
        fail("Malformed compact ontology summary window.");
      }
      const values: Types.TimeSeriesSummary["values"] = {};
      propertyNames.forEach((propertyName, index) => {
        const encoded = propertyValues[index];
        if (encoded == null) return;
        if (!Array.isArray(encoded) || encoded.length !== valueFields.length) {
          fail("Malformed compact ontology summary value.");
        }
        const decoded = Object.fromEntries(
          valueFields.map((field, fieldIndex) => [field, encoded[fieldIndex]]),
        );
        values[propertyName] = {
          ...(valueFields.includes("count")
            ? { count: compactCount(decoded.count, "summary count", fail) }
            : {}),
          ...(valueFields.includes("numeric_count")
            ? {
                numeric_count: compactCount(
                  decoded.numeric_count,
                  "summary numeric count",
                  fail,
                ),
              }
            : {}),
          ...(valueFields.includes("sum")
            ? { sum: compactNullableNumber(decoded.sum, "summary sum", fail) }
            : {}),
          ...(valueFields.includes("mean")
            ? { mean: compactNullableNumber(decoded.mean, "summary mean", fail) }
            : {}),
          ...(valueFields.includes("min")
            ? {
                min: compactNullableNumber(decoded.min, "summary minimum", fail),
              }
            : {}),
          ...(valueFields.includes("max")
            ? {
                max: compactNullableNumber(decoded.max, "summary maximum", fail),
              }
            : {}),
          ...(valueFields.includes("first")
            ? { first: decoded.first ?? null }
            : {}),
          ...(valueFields.includes("last")
            ? { last: decoded.last ?? null }
            : {}),
          ...(valueFields.includes("source_ref_ids")
            ? {
                source_ref_ids: compactStringList(
                  decoded.source_ref_ids,
                  "summary source reference ids",
                  fail,
                ),
              }
            : {}),
        };
      });
      return {
        ...(offset ? { window: windows[Number(windowIndex)] } : {}),
        group: Object.fromEntries(
          groupNames.map((name, index) => [name, groupValues[index]]),
        ),
        observation_count: compactCount(
          rawSummary[offset + 1],
          "summary observation count",
          fail,
        ),
        timestamps: timestampIndexes.map((rawIndex) => {
          if (
            !Number.isInteger(rawIndex) ||
            (rawIndex as number) < 0 ||
            (rawIndex as number) >= timestamps.length
          ) {
            fail("Malformed compact ontology summary timestamp.");
          }
          return timestamps[rawIndex as number]!;
        }),
        values,
      };
    });
  };
}

type SummaryStats = Types.TimeSeriesSummary["values"][string];

/**
 * Version 3 ("columnar"): each summary is
 * [windowIndex | null, groupIndex, observationCount, timestampIndexes, cells].
 * A cell is null (property absent), a bare number (one numeric observation, so
 * count and numeric_count are 1, source_ref_ids is empty, and every other
 * requested field equals the number), a bare string or boolean (one
 * non-numeric observation: count 1, numeric_count 0, sum/mean/min/max null,
 * first and last the value), or the stats array in value_fields order.
 */
function columnarSummaryDecoder(
  schema: Record<string, unknown>,
  fail: Invalid,
): (value: unknown) => Types.TimeSeriesSummary[] {
  const groupNames = compactStringList(
    schema.group_by,
    "summary_format.group_by",
    fail,
  );
  const propertyNames = compactStringList(
    schema.property_names,
    "summary_format.property_names",
    fail,
  );
  const valueFields = compactStringList(
    schema.value_fields,
    "summary_format.value_fields",
    fail,
  );
  const timestamps = compactStringList(
    schema.timestamps,
    "summary_format.timestamps",
    fail,
  );
  const windows = compactStringList(
    schema.windows,
    "summary_format.windows",
    fail,
  );
  const groups = schema.groups;
  if (
    !Array.isArray(groups) ||
    groups.some(
      (group) => !Array.isArray(group) || group.length !== groupNames.length,
    ) ||
    !valueFields.length ||
    valueFields.some((field) => !SUMMARY_VALUE_FIELDS.includes(field)) ||
    new Set(groupNames).size !== groupNames.length ||
    new Set(propertyNames).size !== propertyNames.length ||
    new Set(valueFields).size !== valueFields.length
  ) {
    fail("Malformed compact ontology summary schema.");
  }
  const groupObjects = (groups as unknown[][]).map((group) =>
    Object.fromEntries(groupNames.map((name, index) => [name, group[index]])),
  );

  // Fields decode to the same value types as versions 1 and 2.
  const decodeField = (field: string, raw: unknown): unknown => {
    switch (field) {
      case "count":
        return compactCount(raw, "summary count", fail);
      case "numeric_count":
        return compactCount(raw, "summary numeric count", fail);
      case "sum":
      case "mean":
      case "min":
      case "max":
        return compactNullableNumber(raw, `summary ${field}`, fail);
      case "first":
      case "last":
        return raw ?? null;
      default:
        return compactStringList(raw, "summary source reference ids", fail);
    }
  };
  const expandScalar = (number: number): SummaryStats => {
    const stats: Record<string, unknown> = {};
    for (const field of valueFields) {
      stats[field] =
        field === "count" || field === "numeric_count"
          ? 1
          : field === "source_ref_ids"
            ? []
            : number;
    }
    return stats as SummaryStats;
  };

  const expandText = (text: string | boolean): SummaryStats => {
    const stats: Record<string, unknown> = {};
    for (const field of valueFields) {
      stats[field] =
        field === "count"
          ? 1
          : field === "numeric_count"
            ? 0
            : field === "source_ref_ids"
              ? []
              : field === "first" || field === "last"
                ? text
                : null;
    }
    return stats as SummaryStats;
  };

  return (value) => {
    if (!Array.isArray(value)) return [];
    return value.map((rawSummary) => {
      if (!Array.isArray(rawSummary) || rawSummary.length !== 5) {
        fail("Malformed compact ontology summary.");
      }
      const [windowIndex, groupIndex, observationCount, timestampIndexes, cells] =
        rawSummary as unknown[];
      if (
        !Array.isArray(timestampIndexes) ||
        !Array.isArray(cells) ||
        cells.length !== propertyNames.length
      ) {
        fail("Malformed compact ontology summary arrays.");
      }
      if (
        windowIndex != null &&
        (!Number.isInteger(windowIndex) ||
          (windowIndex as number) < 0 ||
          (windowIndex as number) >= windows.length)
      ) {
        fail("Malformed compact ontology summary window.");
      }
      if (
        !Number.isInteger(groupIndex) ||
        (groupIndex as number) < 0 ||
        (groupIndex as number) >= groupObjects.length
      ) {
        fail("Malformed compact ontology summary group.");
      }
      const values: Types.TimeSeriesSummary["values"] = {};
      propertyNames.forEach((propertyName, index) => {
        const cell = (cells as unknown[])[index];
        if (cell == null) return;
        if (typeof cell === "string" || typeof cell === "boolean") {
          values[propertyName] = expandText(cell);
          return;
        }
        if (typeof cell === "number") {
          values[propertyName] = expandScalar(
            compactNumber(cell, "summary value", fail),
          );
          return;
        }
        if (!Array.isArray(cell) || cell.length !== valueFields.length) {
          fail("Malformed compact ontology summary value.");
        }
        const stats: Record<string, unknown> = {};
        valueFields.forEach((field, fieldIndex) => {
          stats[field] = decodeField(field, cell[fieldIndex]);
        });
        values[propertyName] = stats as SummaryStats;
      });
      return {
        ...(windowIndex == null ? {} : { window: windows[windowIndex as number] }),
        group: { ...groupObjects[groupIndex as number]! },
        observation_count: compactCount(
          observationCount,
          "summary observation count",
          fail,
        ),
        timestamps: (timestampIndexes as unknown[]).map((rawIndex) => {
          if (
            !Number.isInteger(rawIndex) ||
            (rawIndex as number) < 0 ||
            (rawIndex as number) >= timestamps.length
          ) {
            fail("Malformed compact ontology summary timestamp.");
          }
          return timestamps[rawIndex as number]!;
        }),
        values,
      };
    });
  };
}
