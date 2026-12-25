import { useEffect, useMemo, useState } from "react";
import { IconPlus, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import {
  EMPTY_PROPERTY_DEFINITIONS,
  useOntologyVocabulary,
} from "./ontologyVocabulary";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

// --- Property filters: structured rows serialized to the entity list API's
// 'key:op:value' wire strings, so the stored config stays contract-identical.

const STRING_OPS = [
  { op: "eq", label: defineText("is") },
  { op: "neq", label: defineText("is not") },
  { op: "in", label: defineText("is any of") },
  { op: "not_in", label: defineText("is none of") },
  { op: "contains", label: defineText("contains") },
  { op: "not_contains", label: defineText("does not contain") },
  { op: "exists", label: defineText("has any value") },
  { op: "not_exists", label: defineText("has no value") },
] as const;
const NUMERIC_OPS = [
  { op: "eq", label: "=" },
  { op: "gte", label: ">=" },
  { op: "lte", label: "<=" },
  { op: "gt", label: ">" },
  { op: "lt", label: "<" },
  { op: "between", label: defineText("between") },
  { op: "exists", label: defineText("has any value") },
  { op: "not_exists", label: defineText("has no value") },
] as const;

const VALUELESS_OPS = new Set(["exists", "not_exists"]);
const MULTI_VALUE_OPS = new Set(["in", "not_in"]);

interface FilterRow {
  key: string;
  op: string;
  value: string;
  /** "and" joins this row to the previous with AND; "or" merges into the
   * previous row's OR-group. First row has no joiner. */
  joiner: "and" | "or";
}

function encodePart(part: string): string {
  return encodeURIComponent(part);
}

function decodePart(part: string): string {
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
}

function rowToWire(row: FilterRow): string {
  if (VALUELESS_OPS.has(row.op)) return `${encodePart(row.key)}:${row.op}:`;
  if (MULTI_VALUE_OPS.has(row.op)) {
    const values = row.value
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean)
      .map(encodePart)
      .join(",");
    return `${encodePart(row.key)}:${row.op}:${values}`;
  }
  return `${encodePart(row.key)}:${row.op}:${encodePart(row.value)}`;
}

function wireToRow(wire: string, joiner: "and" | "or"): FilterRow | null {
  const first = wire.indexOf(":");
  if (first < 0) return null;
  const second = wire.indexOf(":", first + 1);
  if (second < 0) return null;
  const op = wire.slice(first + 1, second);
  const rawValue = wire.slice(second + 1);
  const value = MULTI_VALUE_OPS.has(op)
    ? rawValue.split(",").map(decodePart).join(", ")
    : decodePart(rawValue);
  return {
    key: decodePart(wire.slice(0, first)),
    op,
    value,
    joiner,
  };
}

function rowComplete(row: FilterRow): boolean {
  return Boolean(row.key && (VALUELESS_OPS.has(row.op) || row.value !== ""));
}

/** rows -> config: each AND-joined row starts a new item; OR-joined rows
 * merge into the previous item as a group (array of wire strings). */
function rowsToConfig(rows: FilterRow[]): unknown[] {
  const items: (string | string[])[] = [];
  for (const row of rows) {
    if (!rowComplete(row)) continue;
    const wire = rowToWire(row);
    if (row.joiner === "or" && items.length > 0) {
      const last = items[items.length - 1];
      if (Array.isArray(last)) last.push(wire);
      else items[items.length - 1] = [last, wire];
    } else {
      items.push(wire);
    }
  }
  return items;
}

function configToRows(value: unknown): FilterRow[] {
  if (!Array.isArray(value)) return [];
  const rows: FilterRow[] = [];
  for (const item of value) {
    const wires = Array.isArray(item)
      ? item.filter((member): member is string => typeof member === "string")
      : typeof item === "string"
        ? [item]
        : [];
    wires.forEach((wire, index) => {
      const row = wireToRow(wire, index === 0 ? "and" : "or");
      if (row) rows.push(row);
    });
  }
  return rows;
}

export function PropertyFiltersBuilder({
  projectId,
  value,
  onChange,
  selectedEntityTypes,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
  selectedEntityTypes?: string[];
}) {
  const { t: i18nT } = useI18n();
  const vocabulary = useOntologyVocabulary(projectId);
  const definitions =
    vocabulary?.propertyDefinitions ?? EMPTY_PROPERTY_DEFINITIONS;

  // One property group PER selected type - operational types explicitly
  // marked - then everything the corpus carries. A type's declared schema is
  // never blurred into another type's.
  const grouped = useMemo(() => {
    const types = vocabulary?.entityTypes ?? [];
    const scoped =
      selectedEntityTypes && selectedEntityTypes.length > 0
        ? types.filter((type) => selectedEntityTypes.includes(type.name))
        : [];
    const typeGroups = scoped
      .filter((type) => type.properties.length > 0)
      .map((type) => ({
        label: defineText("{value0}{value1}", {
          value0: type.display_name || type.name,
          value1: type.operational ? " (operational)" : "",
        }),
        properties: type.properties.map((property) => ({
          name: property.name,
          display_name: property.name,
          value_type: property.type,
          enum_values: property.enum_values ?? [],
        })),
      }));
    const declaredNames = new Set(
      typeGroups.flatMap((group) =>
        group.properties.map((property) => property.name),
      ),
    );
    const extracted = definitions.filter(
      (definition) => !declaredNames.has(definition.name),
    );
    return { typeGroups, extracted };
  }, [vocabulary, selectedEntityTypes, definitions]);

  const byName = useMemo(
    () =>
      new Map(
        [
          ...grouped.typeGroups.flatMap((group) => group.properties),
          ...definitions,
        ].map((definition) => [definition.name, definition]),
      ),
    [grouped, definitions],
  );

  // Draft rows live locally so a freshly-added (still empty) row survives;
  // only complete rows serialize into the saved config.
  const parsedRows = useMemo<FilterRow[]>(() => configToRows(value), [value]);
  const [rows, setRows] = useState<FilterRow[]>(parsedRows);
  const committedToken = useMemo(
    () => JSON.stringify(parsedRows),
    [parsedRows],
  );
  useEffect(() => {
    // External value change (node switch, load): resync the draft.
    setRows((current) => {
      const complete = current.filter(rowComplete);
      return JSON.stringify(complete) === committedToken ? current : parsedRows;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- token captures parsedRows
  }, [committedToken]);

  function commit(next: FilterRow[]) {
    setRows(next);
    const items = rowsToConfig(next);
    onChange(items.length > 0 ? items : undefined);
  }

  function updateRow(index: number, patch: Partial<FilterRow>) {
    const next = rows.map((row, i) =>
      i === index ? { ...row, ...patch } : row,
    );
    commit(next);
  }

  function opsFor(key: string) {
    const definition = byName.get(key);
    if (!definition) return STRING_OPS;
    return ["number", "integer", "date"].includes(definition.value_type)
      ? NUMERIC_OPS
      : STRING_OPS;
  }

  return (
    <div className="space-y-2">
      {rows.map((row, index) => {
        const definition = byName.get(row.key);
        const enumValues = definition?.enum_values ?? [];
        const multi = MULTI_VALUE_OPS.has(row.op);
        const selectedMulti = multi
          ? row.value
              .split(",")
              .map((part) => part.trim())
              .filter(Boolean)
          : [];
        return (
          <div key={index} className="space-y-1">
            {index > 0 ? (
              <div className="inline-flex rounded-md border border-border bg-muted/40 p-0.5">
                {(["and", "or"] as const).map((joiner) => (
                  <button
                    key={joiner}
                    type="button"
                    onClick={() => updateRow(index, { joiner })}
                    className={cn(
                      "rounded px-2 py-0.5 text-caption font-semibold uppercase transition-colors",
                      row.joiner === joiner
                        ? "bg-background text-foreground shadow-sm"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {i18nT(joiner)}
                  </button>
                ))}
              </div>
            ) : null}
            <div className="flex items-center gap-1.5">
              <select
                value={row.key}
                onChange={(event) =>
                  updateRow(index, { key: event.target.value, value: "" })
                }
                className="h-8 w-[38%] rounded-md border border-input bg-transparent px-2 text-xs outline-none dark:bg-input/30"
              >
                <option value="">{i18nT("Property…")}</option>
                {grouped.typeGroups.map((group) => (
                  <optgroup key={i18nT(group.label)} label={i18nT(group.label)}>
                    {group.properties.map((option) => (
                      <option key={option.name} value={option.name}>
                        {option.display_name || option.name}
                      </option>
                    ))}
                  </optgroup>
                ))}
                {grouped.extracted.length > 0 ? (
                  <optgroup label={defineSourceText("Extracted properties")}>
                    {grouped.extracted.map((option) => (
                      <option key={option.name} value={option.name}>
                        {option.display_name || option.name}
                      </option>
                    ))}
                  </optgroup>
                ) : null}
              </select>
              <select
                value={row.op}
                onChange={(event) =>
                  updateRow(index, { op: event.target.value })
                }
                className="h-8 w-[24%] rounded-md border border-input bg-transparent px-2 text-xs outline-none dark:bg-input/30"
              >
                {opsFor(row.key).map((option) => (
                  <option key={option.op} value={option.op}>
                    {i18nT(option.label)}
                  </option>
                ))}
              </select>
              {VALUELESS_OPS.has(row.op) ? (
                <div className="h-8 flex-1" />
              ) : multi && enumValues.length > 0 ? (
                <div className="flex max-h-24 flex-1 flex-wrap gap-1 overflow-y-auto rounded-md border border-input p-1">
                  {enumValues.map((option) => {
                    const active = selectedMulti.includes(option);
                    return (
                      <button
                        key={option}
                        type="button"
                        onClick={() => {
                          const next = active
                            ? selectedMulti.filter((item) => item !== option)
                            : [...selectedMulti, option];
                          updateRow(index, { value: next.join(", ") });
                        }}
                        className={cn(
                          "rounded-full border px-2 py-0.5 text-caption",
                          active
                            ? "selection-glass font-medium text-foreground"
                            : "border-border text-muted-foreground hover:text-foreground",
                        )}
                      >
                        {option}
                      </button>
                    );
                  })}
                </div>
              ) : multi ? (
                <Input
                  value={row.value}
                  onChange={(event) =>
                    updateRow(index, { value: event.target.value })
                  }
                  placeholder={i18nT("Values, comma-separated")}
                  className="h-8 flex-1 text-xs"
                />
              ) : enumValues.length > 0 ? (
                <select
                  value={row.value}
                  onChange={(event) =>
                    updateRow(index, { value: event.target.value })
                  }
                  className="h-8 flex-1 rounded-md border border-input bg-transparent px-2 text-xs outline-none dark:bg-input/30"
                >
                  <option value="">{i18nT("Value…")}</option>
                  {enumValues.map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </select>
              ) : (
                <Input
                  value={row.value}
                  onChange={(event) =>
                    updateRow(index, { value: event.target.value })
                  }
                  placeholder={i18nT("Value")}
                  type={
                    definition &&
                    ["number", "integer"].includes(definition.value_type)
                      ? "number"
                      : definition?.value_type === "date"
                        ? "date"
                        : "text"
                  }
                  className="h-8 flex-1 text-xs"
                />
              )}
              <button
                type="button"
                aria-label={i18nT("Remove filter")}
                onClick={() => commit(rows.filter((_, i) => i !== index))}
                className="rounded p-1 text-muted-foreground hover:text-foreground"
              >
                <IconX className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        );
      })}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-7 gap-1 px-2 text-xs"
        onClick={() =>
          commit([...rows, { key: "", op: "eq", value: "", joiner: "and" }])
        }
      >
        <IconPlus className="h-3.5 w-3.5" /> {i18nT("Add condition")}
      </Button>
    </div>
  );
}
