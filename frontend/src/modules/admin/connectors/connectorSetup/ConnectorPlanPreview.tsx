import { useEffect, useState, type ReactNode } from "react";
import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { isUserSelectableColumnName } from "@/modules/tables/selectableColumns";
import type { SchemaFormDataTableOption } from "../SchemaForm";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

interface ConnectorPlanPreviewProps {
  spec: ConnectorTypeSpec;
  projectId: string;
  config: SchemaFormValue;
  datatableOptions: SchemaFormDataTableOption[];
}

export function ConnectorPlanPreview({
  spec,
  projectId,
  config,
  datatableOptions,
}: ConnectorPlanPreviewProps) {
  const { t: i18nT } = useI18n();
  if (spec.connector_type !== "firecrawl") {
    return (
      <aside className="rounded-lg border border-border bg-surface-raised p-3 text-label text-muted-foreground">
        <h4 className="mb-2 text-sm font-semibold text-foreground">
          {i18nT("Run preview")}
        </h4>
        {i18nT(
          "This connector will materialize the outputs declared by its source after you save and sync it.",
        )}
      </aside>
    );
  }
  return (
    <FirecrawlPlanPreview
      projectId={projectId}
      config={config}
      datatableOptions={datatableOptions}
    />
  );
}

function FirecrawlPlanPreview({
  projectId,
  config,
  datatableOptions,
}: {
  projectId: string;
  config: SchemaFormValue;
  datatableOptions: SchemaFormDataTableOption[];
}) {
  const { t: i18nT } = useI18n();
  const operation = stringValue(config.operation) || "scrape";
  const seedMode = stringValue(config.seed_mode) || "list";
  const seedItems = Array.isArray(config.seed_items)
    ? config.seed_items.filter(
        (item): item is string => typeof item === "string",
      )
    : [];
  const seedTableId = stringValue(config.seed_datatable_id);
  const seedColumn = stringValue(config.seed_column);
  const queryTemplate = stringValue(config.query_template);
  const selectedTable =
    datatableOptions.find((option) => option.id === seedTableId) ?? null;
  const [sampleRows, setSampleRows] = useState<Record<string, unknown>[]>([]);

  useEffect(() => {
    if (seedMode !== "datatable" || !seedTableId) {
      return;
    }
    const controller = new AbortController();
    apiFetch<{ rows?: Record<string, unknown>[] }>(
      `/tables/${encodeURIComponent(seedTableId)}/preview?limit=8`,
      { signal: controller.signal },
    )
      .then((preview) => {
        setSampleRows(preview.rows ?? []);
      })
      .catch((err) => {
        if ((err as { name?: string }).name !== "AbortError") setSampleRows([]);
      });
    return () => controller.abort();
  }, [projectId, seedMode, seedTableId]);

  const outputTableName =
    stringValue(config.output_table_name) || defaultFirecrawlTable(operation);
  const plan = firecrawlPlanLines(operation, config);
  const projectedColumns = firecrawlOutputColumns(operation, config);
  const sourceValues =
    seedMode === "datatable"
      ? seedTableId
        ? firecrawlSampleItems({
            operation,
            rows: sampleRows,
            seedColumn,
            queryTemplate,
            columns:
              selectedTable?.columns
                .map((column) => column.name)
                .filter((name) => isUserSelectableColumnName(name)) ?? [],
          })
        : []
      : seedItems.slice(0, 8);

  return (
    <aside className="sticky top-0 space-y-3 self-start rounded-lg border border-border bg-surface-raised p-3 text-label">
      <div>
        <h4 className="text-sm font-semibold text-foreground">
          {i18nT("Run preview")}
        </h4>
        <p className="mt-1 text-muted-foreground">
          {i18nT(
            "Lodge will run Firecrawl and materialize a DataTable from the result.",
          )}
        </p>
      </div>

      <PreviewBlock title={i18nT("Input")}>
        {seedMode === "datatable" ? (
          <>
            <div className="font-medium text-foreground">
              {selectedTable?.displayName ?? i18nT("Select a DataTable")}
            </div>
            <div className="text-muted-foreground">
              {operation === "search" && queryTemplate
                ? i18nT("Template: {value0}", { value0: queryTemplate })
                : i18nT("Column: {column}", {
                    column: seedColumn || i18nT("select a column or template"),
                  })}
            </div>
            {selectedTable && (
              <div className="text-muted-foreground">
                {typeof selectedTable.rowCount === "number"
                  ? i18nT("{value0} rows available", {
                      value0:
                        selectedTable.rowCount.toLocaleString(
                          getActiveLocale(),
                        ),
                    })
                  : i18nT("Existing Lodge DataTable")}
              </div>
            )}
          </>
        ) : (
          <div className="text-muted-foreground">
            {seedItems.length === 0
              ? i18nT("Add URLs or search queries in Items.")
              : i18nT(
                  "{count, plural, one {# static item} other {# static items}}",
                  { count: seedItems.length },
                )}
          </div>
        )}
      </PreviewBlock>

      <PreviewBlock title={i18nT("What it will do")}>
        <ul className="space-y-1 text-muted-foreground">
          {plan.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </PreviewBlock>

      <PreviewBlock title={i18nT("Items it will send")}>
        {sourceValues.length > 0 ? (
          <ol className="max-h-40 space-y-1 overflow-y-auto pr-1">
            {sourceValues.map((item, index) => (
              <li
                key={`${item}-${index}`}
                className="truncate font-mono text-caption"
              >
                {item}
              </li>
            ))}
          </ol>
        ) : (
          <div className="text-muted-foreground">
            {seedMode === "datatable"
              ? operation === "search"
                ? i18nT(
                    "Pick a table and query template, or a single complete-query column.",
                  )
                : i18nT(
                    "Pick a table and URL column to preview the first values.",
                  )
              : i18nT("Add items to preview the outgoing requests.")}
          </div>
        )}
      </PreviewBlock>

      <PreviewBlock title={i18nT("Output DataTable")}>
        <div className="font-medium text-foreground">{outputTableName}</div>
        <div className="mt-2 flex flex-wrap gap-1">
          {projectedColumns.map((column) => (
            <span
              key={column}
              className="rounded border border-border bg-background px-1.5 py-0.5 font-mono text-caption text-muted-foreground"
            >
              {column}
            </span>
          ))}
        </div>
      </PreviewBlock>
    </aside>
  );
}

function firecrawlSampleItems({
  operation,
  rows,
  seedColumn,
  queryTemplate,
  columns,
}: {
  operation: string;
  rows: Record<string, unknown>[];
  seedColumn: string;
  queryTemplate: string;
  columns: string[];
}): string[] {
  if (operation === "search" && queryTemplate) {
    return rows
      .map((row) => renderFirecrawlQueryTemplate(queryTemplate, row, columns))
      .filter((value) => value.length > 0);
  }
  if (!seedColumn) return [];
  return rows
    .map((row) => row[seedColumn])
    .filter((value) => value !== null && value !== undefined && value !== "")
    .map((value) => String(value));
}

function renderFirecrawlQueryTemplate(
  template: string,
  row: Record<string, unknown>,
  columns: string[],
): string {
  const available = new Set(columns);
  return template
    .replace(/\{([^{}]+)\}/g, (_match, rawColumn: string) => {
      const column = rawColumn.trim();
      if (!available.has(column)) return "";
      const value = row[column];
      return value === null || value === undefined ? "" : String(value);
    })
    .replace(/\s+/g, " ")
    .trim();
}

function PreviewBlock({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="rounded border border-border bg-background p-2">
      <div className="mb-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
        {title}
      </div>
      {children}
    </section>
  );
}

function stringValue(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function numberValue(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function booleanValue(value: unknown, fallback: boolean): boolean {
  return typeof value === "boolean" ? value : fallback;
}

function defaultFirecrawlTable(operation: string): string {
  if (operation === "extract") return "firecrawl_extractions";
  if (operation === "search") return "firecrawl_search_results";
  if (operation === "map") return "firecrawl_site_maps";
  if (operation === "crawl") return "firecrawl_crawl_results";
  return "firecrawl_scrapes";
}

function firecrawlPlanLines(
  operation: string,
  config: SchemaFormValue,
): string[] {
  if (operation === "extract") {
    const recordsField =
      stringValue(config.extraction_records_field) || "records";
    const keyColumns = Array.isArray(config.extraction_key_columns)
      ? config.extraction_key_columns.filter(
          (value): value is string => typeof value === "string",
        )
      : [];
    return [
      `Extract and locally validate every row in the ${recordsField} array.`,
      keyColumns.length > 0
        ? `Upsert rows by ${keyColumns.join(", ")}.`
        : "Upsert rows by source URL and record index.",
    ];
  }
  if (operation === "search") {
    const limit = numberValue(config.search_limit, 10);
    const scrape = booleanValue(config.scrape_search_results, false);
    return [
      `Search each query and keep the top ${limit.toLocaleString(getActiveLocale())} result${
        limit === 1 ? "" : "s"
      }.`,
      scrape
        ? "Fetch page content for every returned result."
        : "Store search-result metadata without fetching each page.",
    ];
  }
  if (operation === "map") {
    return [
      `Map up to ${numberValue(config.map_limit, 5000).toLocaleString(getActiveLocale())} links per source URL.`,
      booleanValue(config.map_include_subdomains, false)
        ? "Include subdomains in discovered links."
        : "Stay on the source domain unless Firecrawl returns otherwise.",
    ];
  }
  if (operation === "crawl") {
    return [
      `Crawl up to ${numberValue(config.crawl_limit, 100).toLocaleString(getActiveLocale())} pages per source URL.`,
      `Stop at depth ${numberValue(config.crawl_max_depth, 2).toLocaleString(getActiveLocale())} or after ${numberValue(
        config.crawl_max_wait_seconds,
        600,
      ).toLocaleString(getActiveLocale())} seconds.`,
      booleanValue(config.crawl_allow_external_links, false)
        ? "Follow external links."
        : "Keep the crawl inside the source site.",
    ];
  }
  return [
    "Fetch each URL once.",
    booleanValue(config.only_main_content, true)
      ? "Store main page content."
      : "Store full page content.",
  ];
}

function firecrawlOutputColumns(
  operation: string,
  config: SchemaFormValue,
): string[] {
  if (operation === "extract") {
    return [
      ...firecrawlExtractionColumns(
        config.extraction_schema,
        stringValue(config.extraction_records_field) || "records",
      ),
      "lodge_source_url",
      "lodge_retrieved_at",
      "lodge_record_index",
      "lodge_extraction_status",
      "lodge_extraction_error",
    ];
  }
  if (operation === "search") {
    const columns = ["query", "url", "title", "description", "rank"];
    if (booleanValue(config.scrape_search_results, false)) {
      columns.push("markdown", "html", "metadata");
    }
    return columns;
  }
  if (operation === "map") {
    return ["source_url", "found_url", "title", "description"];
  }
  if (operation === "crawl") {
    return ["crawl_source_url", "url", "title", "markdown", "status", "depth"];
  }
  return ["url", "title", "markdown", "html", "metadata", "status"];
}

function firecrawlExtractionColumns(
  value: unknown,
  recordsField: string,
): string[] {
  if (typeof value !== "string" || !value.trim()) return ["records schema"];
  try {
    const schema = JSON.parse(value) as {
      properties?: Record<
        string,
        { items?: { properties?: Record<string, unknown> } }
      >;
    };
    const records = schema.properties?.[recordsField];
    const columns = Object.keys(records?.items?.properties ?? {});
    return columns.length > 0 ? columns : ["records schema"];
  } catch {
    return ["invalid schema"];
  }
}
