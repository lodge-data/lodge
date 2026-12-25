import { defineSourceText } from "@/lib/i18n";

import {
  writebackValueText,
  type SourceWritebackColumn,
  type SourceWritebackConflictPolicy,
  type SourceWritebackSettings,
  type SourceWritebackSuggestion,
} from "./sourceWriteback";

/** One row of a value map: the Lodge value and what is written to the source.
 * `source` keeps the stored value (a number stays a number) until edited. */
export interface ValueMapRow {
  key: number;
  lodge: string;
  source: unknown;
}

export interface PropertyDraft {
  sources: SourceWritebackColumn[];
  rows: ValueMapRow[];
}

export interface SourceWritebackDraft {
  conflict: SourceWritebackConflictPolicy;
  properties: Record<string, PropertyDraft>;
}

let nextRowKey = 1;

export function valueMapRow(lodge: string, source: unknown): ValueMapRow {
  nextRowKey += 1;
  return { key: nextRowKey, lodge, source };
}

export function draftFromSettings(
  settings: SourceWritebackSettings,
): SourceWritebackDraft {
  const properties: Record<string, PropertyDraft> = {};
  for (const [name, item] of Object.entries(settings.properties)) {
    properties[name] = {
      sources: item.sources.map((source) => ({ ...source })),
      rows: Object.entries(item.inverse_values).map(([lodge, source]) =>
        valueMapRow(lodge, source),
      ),
    };
  }
  return {
    conflict: settings.conflict,
    properties,
  };
}

export function propertyDraft(
  draft: SourceWritebackDraft,
  property: string,
): PropertyDraft {
  return draft.properties[property] ?? { sources: [], rows: [] };
}

export function withProperty(
  draft: SourceWritebackDraft,
  property: string,
  next: PropertyDraft,
): SourceWritebackDraft {
  return { ...draft, properties: { ...draft.properties, [property]: next } };
}

function sameSource(left: SourceWritebackColumn, right: SourceWritebackColumn) {
  return (
    left.datatable_id === right.datatable_id && left.column === right.column
  );
}

/** Confirm a suggestion into a property's draft: its column joins the
 * sources and its value pairs fill the map. A pair the admin already wrote
 * for the same Lodge value is kept, never replaced. */
export function confirmSuggestion(
  current: PropertyDraft,
  suggestion: SourceWritebackSuggestion,
): PropertyDraft {
  const source = {
    datatable_id: suggestion.datatable_id,
    column: suggestion.column,
  };
  const sources = current.sources.some((item) => sameSource(item, source))
    ? current.sources
    : [...current.sources, source];
  const known = new Set(current.rows.map((row) => row.lodge));
  const added = Object.entries(suggestion.inverse_values)
    .filter(([lodge]) => !known.has(lodge))
    .map(([lodge, value]) => valueMapRow(lodge, value));
  return { sources, rows: [...current.rows, ...added] };
}

/** The first problem that stops the draft from being saved, or null. */
export function draftProblem(draft: SourceWritebackDraft): string | null {
  for (const [name, item] of Object.entries(draft.properties)) {
    const seen = new Set<string>();
    for (const row of item.rows) {
      if (seen.has(row.lodge)) {
        return defineSourceText(
          '{property} maps the Lodge value "{value}" twice. Keep one row for it.',
          { property: name, value: row.lodge },
        );
      }
      seen.add(row.lodge);
    }
  }
  return null;
}

/** The settings a draft saves as. A property with no sources and no value
 * map is left out, so it keeps the default: write the value as Lodge holds it
 * into the cell it was read from. */
export function settingsFromDraft(
  draft: SourceWritebackDraft,
): SourceWritebackSettings {
  const properties: SourceWritebackSettings["properties"] = {};
  for (const [name, item] of Object.entries(draft.properties)) {
    if (item.sources.length === 0 && item.rows.length === 0) continue;
    properties[name] = {
      sources: item.sources.map((source) => ({ ...source })),
      inverse_values: Object.fromEntries(
        item.rows.map((row) => [row.lodge, row.source]),
      ),
    };
  }
  return {
    conflict: draft.conflict,
    properties,
  };
}

/** True when saving the draft would change the stored settings. */
export function draftChanged(
  draft: SourceWritebackDraft,
  stored: SourceWritebackSettings,
): boolean {
  return (
    JSON.stringify(normalized(settingsFromDraft(draft))) !==
    JSON.stringify(normalized(stored))
  );
}

function normalized(settings: SourceWritebackSettings) {
  return {
    conflict: settings.conflict,
    properties: Object.keys(settings.properties)
      .sort()
      .map((name) => {
        const item = settings.properties[name];
        return [
          name,
          item.sources.map((source) => [source.datatable_id, source.column]),
          Object.keys(item.inverse_values)
            .sort()
            .map((lodge) => [
              lodge,
              writebackValueText(item.inverse_values[lodge]),
            ]),
        ];
      }),
  };
}
