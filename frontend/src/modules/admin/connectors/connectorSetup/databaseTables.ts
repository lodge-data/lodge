import { useState } from "react";
import { apiFetch, ApiRequestError } from "@/api/client";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";

/** Databases whose tables Lodge can list, so a person ticks them by name. */
export function listsTables(spec: ConnectorTypeSpec | null): boolean {
  return spec?.connector_type === "postgres_readonly";
}

export interface DatabaseTable {
  schema_name: string;
  name: string;
  /** The database's own estimate; null when it has none. */
  rows: number | null;
  columns: string[];
  can_sync: boolean;
}

export interface DatabaseTableList {
  tables: DatabaseTable[];
  /** The database has more tables than one listing returns. */
  more: boolean;
}

/** The config fields that say which database, as opposed to what to read. */
export const DATABASE_FIELDS = ["host", "port", "database", "username"] as const;

/** Read a pasted `postgres://user:password@host:port/database` address. */
export function parseDatabaseAddress(
  text: string,
): { config: SchemaFormValue; password: string } | null {
  if (!/^postgres(ql)?:\/\//i.test(text.trim())) return null;
  try {
    const url = new URL(text.trim());
    const config: SchemaFormValue = { port: Number(url.port) || 5432 };
    if (url.hostname) config.host = url.hostname;
    const database = decodeURIComponent(url.pathname.slice(1));
    if (database) config.database = database;
    if (url.username) config.username = decodeURIComponent(url.username);
    return { config, password: decodeURIComponent(url.password) };
  } catch {
    return null;
  }
}

/** The schemas that hold tables, the one with the most first. */
export function schemaNames(tables: DatabaseTable[]): string[] {
  const counts = new Map<string, number>();
  for (const table of tables)
    counts.set(table.schema_name, (counts.get(table.schema_name) ?? 0) + 1);
  return [...counts]
    .sort(([a, left], [b, right]) => right - left || a.localeCompare(b))
    .map(([name]) => name);
}

/** Keep the ticked tables this database really has, on a schema it has. */
export function settleSelection(
  config: SchemaFormValue,
  { tables }: DatabaseTableList,
): SchemaFormValue {
  const schemas = schemaNames(tables);
  const schema = schemas.includes(String(config.schema))
    ? String(config.schema)
    : (schemas[0] ?? "public");
  const offered = new Set(
    tables
      .filter((table) => table.schema_name === schema && table.can_sync)
      .map((table) => table.name),
  );
  const chosen = Array.isArray(config.tables) ? (config.tables as string[]) : [];
  return {
    ...config,
    schema,
    tables: chosen.filter((name) => offered.has(name)),
    materialize_tables: true,
  };
}

/** Which of a step's errors belong to signing in, not to choosing tables. */
export function signInErrors(
  configErrors: Record<string, string>,
  credentialsErrors: Record<string, string>,
): Record<string, string> {
  const fields: readonly string[] = DATABASE_FIELDS;
  return {
    ...Object.fromEntries(
      Object.entries(configErrors).filter(([key]) => fields.includes(key)),
    ),
    ...credentialsErrors,
  };
}

/** Sign in to a database and list its tables. */
export function useDatabaseTables() {
  const [list, setList] = useState<DatabaseTableList | null>(null);
  const [loading, setLoading] = useState(false);

  const load = async (
    projectId: string,
    config: SchemaFormValue,
    password: string,
    reuseId: string,
  ): Promise<{ list: DatabaseTableList } | { error: string }> => {
    setLoading(true);
    try {
      const found = await apiFetch<DatabaseTableList>("/connectors/database-tables", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          ...Object.fromEntries(DATABASE_FIELDS.map((key) => [key, config[key]])),
          ...(reuseId
            ? { reuse_credentials_from_connector_id: reuseId }
            : { password }),
        }),
      });
      setList(found);
      return { list: found };
    } catch (err) {
      const detail = err instanceof ApiRequestError ? err.detail : null;
      return {
        error:
          detail ||
          defineSourceText("Lodge could not reach the database. Try again."),
      };
    } finally {
      setLoading(false);
    }
  };
  return { list, loading, load };
}
