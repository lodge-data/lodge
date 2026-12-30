import { useState } from "react";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { SearchField } from "@/components/ui/search-field";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { SchemaForm } from "../SchemaForm";
import { stripDisplayName } from "../schemaUtils";
import {
  parseDatabaseAddress,
  schemaNames,
  type DatabaseTableList,
} from "./databaseTables";
import type { SavedKeyChoice } from "./useSavedKeyChoice";

const FIELD =
  "h-9 w-full rounded-lg border border-input bg-background px-2.5 text-body focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** Sign in to a database: where it is, and who to sign in as, on one screen. */
export function DatabaseSignInStep({
  spec,
  choice,
  config,
  onConfigChange,
  credentials,
  onCredentialsChange,
  errors,
}: {
  spec: ConnectorTypeSpec;
  choice: SavedKeyChoice;
  config: SchemaFormValue;
  onConfigChange: (value: SchemaFormValue) => void;
  credentials: SchemaFormValue;
  onCredentialsChange: (value: SchemaFormValue) => void;
  errors: Record<string, string>;
}) {
  const schema = stripDisplayName(spec.config_schema);
  const hide = (shown: string[]) =>
    new Set(Object.keys(schema.properties ?? {}).filter((key) => !shown.includes(key)));
  const changeConfig = (next: SchemaFormValue) => {
    const pasted = parseDatabaseAddress(String(next.host ?? ""));
    if (!pasted) return onConfigChange(next);
    onConfigChange({ ...next, host: "", ...pasted.config });
    if (pasted.password)
      onCredentialsChange({ ...credentials, password: pasted.password });
  };
  const props = { schema, value: config, onChange: changeConfig, errors };
  return (
    <div className="space-y-4">
      {choice.candidates.length > 0 && (
        <label className="block space-y-1 text-body">
          <span>{defineSourceText("Database")}</span>
          <select
            className={FIELD}
            value={choice.reuseId}
            onChange={(event) => choice.setReuseId(event.target.value)}
          >
            {choice.candidates.map((source) => (
              <option key={source.id} value={source.id}>
                {source.display_name}
              </option>
            ))}
            <option value="">{defineSourceText("Another database")}</option>
          </select>
        </label>
      )}
      {!choice.reuseId && (
        <>
          <p className="text-body text-muted-foreground">
            {defineSourceText(
              "Fill these in, or paste a postgres:// address into Host.",
            )}
          </p>
          <SchemaForm
            {...props}
            hiddenFields={hide(["host", "database", "username"])}
            idPrefix="database-sign-in"
          />
          <SchemaForm
            schema={spec.credentials_schema}
            value={credentials}
            onChange={onCredentialsChange}
            errors={errors}
            idPrefix="database-password"
          />
          <details open={Boolean(errors.port) || undefined} className="border-t pt-3">
            <summary className="cursor-pointer text-sm">
              {defineSourceText("Advanced settings")}
            </summary>
            <div className="pt-3">
              <SchemaForm
                {...props}
                hiddenFields={hide(["port"])}
                idPrefix="database-advanced"
              />
            </div>
          </details>
        </>
      )}
    </div>
  );
}

/** Tick the tables to bring in, from the ones the database really has. */
export function ChooseTablesStep({
  list,
  config,
  onChange,
}: {
  list: DatabaseTableList;
  config: SchemaFormValue;
  onChange: (value: SchemaFormValue) => void;
}) {
  const { formatNumber } = useI18n();
  const [search, setSearch] = useState("");
  const schemas = schemaNames(list.tables);
  const chosen = Array.isArray(config.tables) ? (config.tables as string[]) : [];
  const inSchema = list.tables.filter((table) => table.schema_name === config.schema);
  const query = search.trim().toLowerCase();
  const shown = inSchema.filter(
    (table) =>
      !query ||
      [table.name, ...table.columns].some((text) => text.toLowerCase().includes(query)),
  );
  const selectable = shown.filter((table) => table.can_sync).map((table) => table.name);
  const allChosen =
    selectable.length > 0 && selectable.every((name) => chosen.includes(name));
  const choose = (tables: string[]) => onChange({ ...config, tables });

  if (list.tables.length === 0)
    return (
      <p className="text-body">
        {defineSourceText(
          "This username cannot read any tables. Give it access to some, or go back and use another one.",
        )}
      </p>
    );
  return (
    <div className="space-y-3">
      {schemas.length > 1 && (
        <label className="block space-y-1 text-body">
          <span>{defineSourceText("Schema")}</span>
          <select
            className={FIELD}
            value={String(config.schema)}
            onChange={(event) =>
              onChange({ ...config, schema: event.target.value, tables: [] })
            }
          >
            {schemas.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
      )}
      {inSchema.length > 8 && (
        <SearchField
          label={defineSourceText("Search tables")}
          placeholder={defineSourceText("Search tables")}
          value={search}
          onValueChange={setSearch}
        />
      )}
      <div className="flex items-center justify-between gap-3 text-body">
        <span aria-live="polite" className="text-muted-foreground">
          {defineSourceText("{count} selected", { count: chosen.length })}
        </span>
        {selectable.length > 1 && (
          <button
            type="button"
            className="underline underline-offset-2"
            onClick={() =>
              choose(
                allChosen
                  ? chosen.filter((name) => !selectable.includes(name))
                  : [...new Set([...chosen, ...selectable])],
              )
            }
          >
            {allChosen ? defineSourceText("Clear all") : defineSourceText("Select all")}
          </button>
        )}
      </div>
      {shown.length === 0 ? (
        <p className="text-body text-muted-foreground">
          {defineSourceText("No tables match your search.")}
        </p>
      ) : (
        <ul className="divide-y border-y">
          {shown.map((table) => (
            <li key={table.name}>
              <label
                className={
                  table.can_sync
                    ? "flex cursor-pointer items-start gap-3 px-1 py-2.5 hover:bg-surface-hover"
                    : "flex items-start gap-3 px-1 py-2.5 text-muted-foreground"
                }
              >
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 shrink-0"
                  disabled={!table.can_sync}
                  checked={chosen.includes(table.name)}
                  onChange={(event) =>
                    choose(
                      event.target.checked
                        ? [...chosen, table.name]
                        : chosen.filter((name) => name !== table.name),
                    )
                  }
                />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline justify-between gap-3 text-body">
                    <span className="min-w-0 break-words font-medium">{table.name}</span>
                    {table.rows !== null && (
                      <span className="shrink-0 text-label text-muted-foreground">
                        {defineSourceText("about {count} rows", {
                          count: formatNumber(table.rows),
                        })}
                      </span>
                    )}
                  </span>
                  <span
                    className="block truncate text-label text-muted-foreground"
                    title={table.columns.join(", ")}
                  >
                    {table.can_sync
                      ? table.columns.join(", ")
                      : defineSourceText(
                          "Lodge can't follow changes here. It needs a numeric id or an updated_at column.",
                        )}
                  </span>
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {list.more && (
        <p className="text-label text-muted-foreground">
          {defineSourceText("Only the first {count} tables are listed.", {
            count: formatNumber(list.tables.length),
          })}
        </p>
      )}
    </div>
  );
}
