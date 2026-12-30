import { defineSourceText, localizeText } from "@/lib/i18n";
import { LIBRARY_DESCRIPTIONS } from "../connectorLibraryDescriptions";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import type { ProjectDataTableSummary } from "@/modules/transforms/api";
import { isUserSelectableColumnName } from "@/modules/tables/selectableColumns";
import type { SchemaFormDataTableOption } from "../SchemaForm";
import type { ConnectionAccess } from "./types";
import { listsTables } from "./databaseTables";

export function toSchemaDataTableOption(
  table: ProjectDataTableSummary,
): SchemaFormDataTableOption {
  return {
    id: table.id,
    displayName: table.display_name,
    columns: table.columns,
    rowCount: table.row_count,
  };
}

export function suggestedSearchQueryTemplate(
  columns: SchemaFormDataTableOption["columns"],
): string {
  const available = new Set(
    columns
      .map((column) => column.name)
      .filter(
        (name) => typeof name === "string" && isUserSelectableColumnName(name),
      ),
  );
  const preferred = [
    "full_name",
    "name",
    "given_name",
    "family_name",
    "organization",
    "company",
    "job_title",
    "title",
    "email",
    "phone",
  ].filter((name) => available.has(name));
  const fallback = columns
    .map((column) => column.name)
    .filter(
      (name) =>
        typeof name === "string" &&
        isUserSelectableColumnName(name) &&
        !preferred.includes(name),
    )
    .slice(0, Math.max(0, 3 - preferred.length));
  return [...preferred, ...fallback]
    .slice(0, 4)
    .map((name) => `{${name}}`)
    .join(" ");
}

export function validateConnectorConfigForUi(
  spec: ConnectorTypeSpec,
  config: SchemaFormValue,
  datatableOptions: SchemaFormDataTableOption[],
): string | null {
  if (spec.connector_type !== "firecrawl") return null;
  const operation = stringValue(config.operation) || "scrape";
  const seedMode = stringValue(config.seed_mode) || "list";
  if (operation !== "search" || seedMode !== "datatable") return null;
  const seedTableId = stringValue(config.seed_datatable_id);
  const seedColumn = stringValue(config.seed_column);
  const queryTemplate = stringValue(config.query_template);
  const selectedTable =
    datatableOptions.find((option) => option.id === seedTableId) ?? null;
  if (!selectedTable) return "Pick the source DataTable for this search node.";
  if (!queryTemplate && !seedColumn) {
    return "Build a search query template from columns, or select a column that already contains complete queries.";
  }
  if (!queryTemplate) return null;

  const available = new Set(
    selectedTable.columns
      .map((column) => column.name)
      .filter((name) => isUserSelectableColumnName(name)),
  );
  const missing = extractTemplateColumns(queryTemplate).filter(
    (column) => !available.has(column),
  );
  if (missing.length > 0) {
    return `Query template uses unknown column${missing.length === 1 ? "" : "s"}: ${missing.join(", ")}`;
  }
  return null;
}

export function extractTemplateColumns(template: string): string[] {
  return [
    ...new Set(
      Array.from(template.matchAll(/\{([^{}]+)\}/g))
        .map((match) => match[1]?.trim() ?? "")
        .filter(Boolean),
    ),
  ];
}

function stringValue(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function filterConnectorTypes(
  types: ConnectorTypeSpec[] | null,
  search: string,
) {
  const query = search.trim().toLowerCase();
  return (types ?? []).filter(
    (type) =>
      !query ||
      [
        type.display_name,
        type.connector_type,
        // Descriptions are message descriptors; search the words the user sees.
        localizeText(LIBRARY_DESCRIPTIONS[type.connector_type] ?? ""),
      ]
        .join(" ")
        .toLowerCase()
        .includes(query),
  );
}

const NO_REUSE = { reuseId: "", reusesAccount: false };

export function connectorSetupStages(
  selectedSpec: ConnectorTypeSpec | null,
  accountId: string,
  effectiveCredentials: SchemaFormValue,
  /** A key reused from another connection. On a shared login it keeps that
   *  login's access, so there is no access to choose. */
  reuse: { reuseId: string; reusesAccount: boolean } = NO_REUSE,
) {
  const needsCredentials =
    !selectedSpec?.supports_oauth &&
    !accountId &&
    (selectedSpec?.credentials_schema.required?.length ?? 0) > 0;
  // A database is signed in to first, so its tables can be offered by name.
  const picksTables = listsTables(selectedSpec) && !accountId;
  const stages = [
    ...(selectedSpec?.supports_oauth ? ["account"] : []),
    ...(picksTables ? ["database", "tables"] : ["source"]),
    ...(needsCredentials && !picksTables ? ["credentials"] : []),
    ...(!selectedSpec?.supports_oauth &&
    !accountId &&
    !reuse.reusesAccount &&
    (selectedSpec?.connector_type === "azure_blob" ||
      Object.keys(effectiveCredentials).length > 0 ||
      Boolean(reuse.reuseId) ||
      needsCredentials)
      ? ["access"]
      : []),
    "review",
  ];
  const titles: Record<string, string> = {
    account: defineSourceText("Connect your account"),
    source: defineSourceText("Choose what to connect"),
    database: defineSourceText("Sign in to your database"),
    tables: defineSourceText("Choose tables"),
    credentials: defineSourceText("Connect your account"),
    access: defineSourceText("Choose access"),
    review: defineSourceText("Review and connect"),
  };
  // No account will be created or reused, so the connection belongs to the
  // project and per-account sharing and grants do not apply to it.
  const projectOwned =
    Boolean(selectedSpec) &&
    !stages.includes("account") &&
    !stages.includes("access") &&
    !reuse.reusesAccount;
  return { stages, titles, projectOwned };
}

export function connectionActionLabel(action: string, spec?: ConnectorTypeSpec | null) {
  if (action === "read") return defineSourceText("Read");
  if (action === "gmail.send") return defineSourceText("Send email");
  const [, entity, operation] = action.split(".");
  const declared = spec?.write_record_types.find((item) => item.name === entity)
    ?.action_labels?.[operation];
  if (declared) return declared;
  const record = entity.replace(/([a-z])([A-Z])/g, "$1 $2");
  if (operation === "create") return defineSourceText("Create {record}", { record });
  if (operation === "update") return defineSourceText("Update {record}", { record });
  if (operation === "remove") return defineSourceText("Remove {record}", { record });
  // An unlisted operation keeps its own name so a grant never reads as another.
  return `${operation} ${record}`;
}

/** Sharing for a key copied from a connection in this project: the copy can
 *  serve this project or its owner, never other projects or everyone. */
export function accessWithinProject(
  access: ConnectionAccess,
  projectId: string,
): ConnectionAccess {
  if (access.audience === "personal") {
    return { ...access, project_ids: access.project_ids.filter((id) => id === projectId) };
  }
  return { ...access, audience: "projects", project_ids: [projectId] };
}
