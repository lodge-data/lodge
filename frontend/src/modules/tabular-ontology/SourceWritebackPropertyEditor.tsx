import { useState } from "react";
import { IconLoader2, IconPlus, IconSparkles, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  defineSourceText,
  formatNumber,
  formatPercent,
  useI18n,
} from "@/lib/i18n";

import {
  suggestSourceWriteback,
  writebackValueText,
  type SourceWritebackSuggestion,
} from "./sourceWriteback";
import {
  confirmSuggestion,
  valueMapRow,
  type PropertyDraft,
} from "./sourceWritebackDraft";

interface Props {
  mappingId: string;
  property: string;
  /** The mapping column the property is read from. */
  column: string;
  value: PropertyDraft;
  onChange: (next: PropertyDraft) => void;
  tableName: (datatableId: string) => string;
  onTableNamed: (datatableId: string, name: string) => void;
  disabled: boolean;
}

/** One mapped property: the source columns it is written to and the map from
 * Lodge values to source values. "Suggest" only proposes; the admin confirms a
 * suggestion into the draft, and nothing is stored until the panel is saved. */
export function SourceWritebackPropertyEditor({
  mappingId,
  property,
  column,
  value,
  onChange,
  tableName,
  onTableNamed,
  disabled,
}: Props) {
  const { t: i18nT, locale } = useI18n();
  const [suggestions, setSuggestions] = useState<
    SourceWritebackSuggestion[] | null
  >(null);
  const [suggesting, setSuggesting] = useState(false);
  const [suggestError, setSuggestError] = useState<string | null>(null);

  const suggest = async () => {
    setSuggesting(true);
    setSuggestError(null);
    try {
      const response = await suggestSourceWriteback(mappingId, property);
      for (const item of response.suggestions) {
        onTableNamed(item.datatable_id, item.table_name);
      }
      setSuggestions(response.suggestions);
    } catch (cause) {
      setSuggestError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Could not find source columns"),
      );
    } finally {
      setSuggesting(false);
    }
  };

  const confirm = (suggestion: SourceWritebackSuggestion) => {
    onChange(confirmSuggestion(value, suggestion));
    setSuggestions(null);
  };

  const setRow = (key: number, patch: { lodge?: string; source?: string }) =>
    onChange({
      ...value,
      rows: value.rows.map((row) => (row.key === key ? { ...row, ...patch } : row)),
    });

  return (
    <section
      className="space-y-2 rounded border border-border px-2 py-2"
      data-testid={`source-writeback-property-${property}`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate font-medium">{property}</p>
          <p className="truncate text-muted-foreground">
            {i18nT("Read from column {column}", { column })}
          </p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => void suggest()}
          disabled={disabled || suggesting}
          data-testid={`source-writeback-suggest-${property}`}
        >
          {suggesting ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconSparkles className="h-3.5 w-3.5" />
          )}
          {i18nT("Suggest")}
        </Button>
      </div>

      {value.sources.length === 0 ? (
        <p className="text-muted-foreground">
          {i18nT(
            "Written to the cell its value was read from. A mapping that reads a derived table needs a source column here.",
          )}
        </p>
      ) : (
        <ul className="space-y-1">
          {value.sources.map((source) => (
            <li
              key={`${source.datatable_id}:${source.column}`}
              className="flex items-center justify-between gap-2"
            >
              <span className="truncate">
                {i18nT("{table}, column {column}", {
                  table: tableName(source.datatable_id),
                  column: source.column,
                })}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={i18nT("Remove source column")}
                disabled={disabled}
                onClick={() =>
                  onChange({
                    ...value,
                    sources: value.sources.filter((item) => item !== source),
                  })
                }
              >
                <IconX className="h-3.5 w-3.5" />
              </Button>
            </li>
          ))}
        </ul>
      )}

      {suggestError ? <p className="text-destructive">{suggestError}</p> : null}
      {suggestions ? (
        <SuggestionList
          suggestions={suggestions}
          onConfirm={confirm}
          onDismiss={() => setSuggestions(null)}
          locale={locale}
        />
      ) : null}

      <div className="space-y-1">
        <p className="text-muted-foreground">{i18nT("Value map")}</p>
        {value.rows.length === 0 ? (
          <p className="text-muted-foreground">
            {i18nT("No value map: the value is written as Lodge holds it.")}
          </p>
        ) : (
          value.rows.map((row) => (
            <div key={row.key} className="flex items-center gap-1">
              <Input
                className="h-7 text-xs"
                value={row.lodge}
                aria-label={i18nT("Lodge value")}
                placeholder={i18nT("Lodge value")}
                disabled={disabled}
                onChange={(event) => setRow(row.key, { lodge: event.target.value })}
              />
              <span className="text-muted-foreground">{i18nT("to")}</span>
              <Input
                className="h-7 text-xs"
                value={writebackValueText(row.source)}
                aria-label={i18nT("Source value")}
                placeholder={i18nT("Source value")}
                disabled={disabled}
                onChange={(event) => setRow(row.key, { source: event.target.value })}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={i18nT("Remove value pair")}
                disabled={disabled}
                onClick={() =>
                  onChange({
                    ...value,
                    rows: value.rows.filter((item) => item.key !== row.key),
                  })
                }
              >
                <IconX className="h-3.5 w-3.5" />
              </Button>
            </div>
          ))
        )}
        <Button
          type="button"
          variant="ghost"
          size="xs"
          disabled={disabled}
          onClick={() =>
            onChange({ ...value, rows: [...value.rows, valueMapRow("", "")] })
          }
          data-testid={`source-writeback-add-pair-${property}`}
        >
          <IconPlus className="h-3.5 w-3.5" />
          {i18nT("Add value pair")}
        </Button>
      </div>
    </section>
  );
}

function SuggestionList({
  suggestions,
  onConfirm,
  onDismiss,
  locale,
}: {
  suggestions: SourceWritebackSuggestion[];
  onConfirm: (suggestion: SourceWritebackSuggestion) => void;
  onDismiss: () => void;
  locale: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="space-y-2 rounded border border-dashed border-border bg-muted/30 px-2 py-2"
      data-testid="source-writeback-suggestions"
    >
      {suggestions.length === 0 ? (
        <p className="text-muted-foreground">
          {i18nT(
            "No source column holds these values consistently enough to suggest.",
          )}
        </p>
      ) : (
        suggestions.map((suggestion) => (
          <div
            key={`${suggestion.datatable_id}:${suggestion.column}`}
            className="space-y-1"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate font-medium">
                {i18nT("{table}, column {column}", {
                  table: suggestion.table_name,
                  column: suggestion.column,
                })}
              </span>
              <span className="shrink-0 text-muted-foreground">
                {i18nT("{share} of sampled rows agree", {
                  share: formatPercent(suggestion.agreement, locale),
                })}
              </span>
            </div>
            <ul className="space-y-0.5 text-muted-foreground">
              {suggestion.observed.map((pair) => (
                <li key={`${writebackValueText(pair.lodge_value)}=>${writebackValueText(pair.source_value)}`}>
                  {i18nT("{lodge} in Lodge, {source} in the source ({rows} rows)", {
                    lodge: writebackValueText(pair.lodge_value) || i18nT("empty"),
                    source: writebackValueText(pair.source_value) || i18nT("empty"),
                    rows: formatNumber(pair.rows, locale),
                  })}
                </li>
              ))}
            </ul>
            <Button
              type="button"
              variant="outline"
              size="xs"
              onClick={() => onConfirm(suggestion)}
              data-testid="source-writeback-use-suggestion"
            >
              {i18nT("Use this source")}
            </Button>
          </div>
        ))
      )}
      <Button type="button" variant="ghost" size="xs" onClick={onDismiss}>
        {i18nT("Dismiss")}
      </Button>
    </div>
  );
}
