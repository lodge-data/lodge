import { useState } from "react";
import { Button } from "@/components/ui/button";
import { SearchField } from "@/components/ui/search-field";
import { useI18n } from "@/lib/i18n";
import type {
  AccessVocabularyDimension,
  FolderAccessInput,
  NamedKey,
} from "./types";

const PAGE_SIZE = 12;

function RulePicker({
  label,
  options,
  selected,
  onChange,
}: {
  label: string;
  options: NamedKey[];
  selected: string[];
  onChange: (ids: string[]) => void;
}) {
  const { t: i18nT } = useI18n();
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const selection = new Set(selected);
  const chosen = options.filter((key) => selection.has(key.id));
  const query = search.trim().toLocaleLowerCase();
  const includesQuery = (key: NamedKey) =>
    key.name.toLocaleLowerCase().includes(query);
  const matches = options.filter(
    (key) => !selection.has(key.id) && includesQuery(key),
  );

  return (
    <fieldset className="min-w-0 space-y-2">
      <legend className="mb-1 text-sm font-medium">{label}</legend>
      {chosen.length > 0 && (
        <ul
          aria-label={i18nT("Selected rules")}
          className="max-h-32 divide-y overflow-y-auto rounded-md border"
        >
          {chosen.map((key) => (
            <li key={key.id}>
              <label className="flex cursor-pointer items-start gap-2 px-3 py-1.5 hover:bg-surface-hover">
                <input
                  type="checkbox"
                  className="mt-1 shrink-0"
                  checked
                  onChange={() =>
                    onChange(selected.filter((id) => id !== key.id))
                  }
                />
                <span className="min-w-0 break-words">{key.name}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {options.length > 0 && (
        <SearchField
          label={i18nT("Search {name}", { name: label })}
          placeholder={i18nT("Search access rules")}
          density="compact"
          value={search}
          onValueChange={(value) => {
            setSearch(value);
            setLimit(PAGE_SIZE);
          }}
        />
      )}
      {matches.length > 0 && (
        <ul
          aria-label={i18nT("Available rules")}
          className="max-h-36 divide-y overflow-y-auto rounded-md border"
        >
          {matches.slice(0, limit).map((key) => (
            <li key={key.id}>
              <label className="flex cursor-pointer items-start gap-2 px-3 py-1.5 hover:bg-surface-hover">
                <input
                  type="checkbox"
                  className="mt-1 shrink-0"
                  checked={false}
                  onChange={() => onChange([...selected, key.id])}
                />
                <span className="min-w-0 break-words">{key.name}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {limit < matches.length && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setLimit(limit + PAGE_SIZE)}
        >
          {i18nT("Show more ({count} remaining)", {
            count: matches.length - limit,
          })}
        </Button>
      )}
      {query && matches.length === 0 && (
        <p role="status" className="text-muted-foreground">
          {chosen.some(includesQuery)
            ? i18nT("All matching rules are selected.")
            : i18nT("No matching rules")}
        </p>
      )}
    </fieldset>
  );
}

export function LibraryFolderAccessFields({
  dimensions,
  settings,
  disabled,
  onChange,
}: {
  dimensions: AccessVocabularyDimension[];
  settings: FolderAccessInput;
  disabled: boolean;
  onChange: (settings: FolderAccessInput) => void;
}) {
  const { t: i18nT } = useI18n();
  const available = dimensions.filter((dimension) => dimension.keys.length > 0);
  const markings = available
    .filter((dimension) => dimension.kind === "marking")
    .flatMap((dimension) =>
      dimension.keys.map((key) => ({
        id: key.id,
        name: `${dimension.name} · ${key.name}`,
      })),
    );

  return (
    <fieldset
      disabled={disabled}
      className="min-w-0 space-y-4 divide-y [&>*+*]:pt-3"
    >
      <p className="text-muted-foreground">
        {available.length === 0
          ? i18nT(
              "There is nothing to restrict by yet. An administrator adds dimensions and markings in Access control.",
            )
          : i18nT("Folder restrictions also apply to items inside.")}
      </p>
      {available
        .filter((dimension) => dimension.kind === "scope")
        .map((dimension) => (
          <RulePicker
            key={dimension.id}
            label={dimension.name}
            options={dimension.keys}
            selected={
              settings.scopes.find(
                (scope) => scope.dimension_id === dimension.id,
              )?.key_ids ?? []
            }
            onChange={(ids) =>
              onChange({
                ...settings,
                scopes: [
                  ...settings.scopes.filter(
                    (scope) => scope.dimension_id !== dimension.id,
                  ),
                  ...(ids.length
                    ? [{ dimension_id: dimension.id, key_ids: ids }]
                    : []),
                ],
              })
            }
          />
        ))}
      {markings.length > 0 && (
        <RulePicker
          label={i18nT("Required clearances")}
          options={markings}
          selected={settings.markings}
          onChange={(ids) => onChange({ ...settings, markings: ids })}
        />
      )}
    </fieldset>
  );
}
