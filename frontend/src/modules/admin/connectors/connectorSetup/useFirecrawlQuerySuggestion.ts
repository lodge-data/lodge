import { useEffect } from "react";
import type { SchemaFormValue } from "@/api/types";
import type { SchemaFormDataTableOption } from "../SchemaForm";
import { suggestedSearchQueryTemplate } from "./helpers";

/** A Firecrawl search seeded from a table starts with a query built from that
 *  table's columns, until the person writes their own. */
export function useFirecrawlQuerySuggestion(
  connectorType: string | null,
  effectiveConfig: SchemaFormValue,
  datatableOptions: SchemaFormDataTableOption[],
  setConfig: (update: (current: SchemaFormValue) => SchemaFormValue) => void,
) {
  useEffect(() => {
    if (connectorType !== "firecrawl") return;
    const operation =
      typeof effectiveConfig.operation === "string"
        ? effectiveConfig.operation
        : "";
    const seedMode =
      typeof effectiveConfig.seed_mode === "string"
        ? effectiveConfig.seed_mode
        : "";
    const queryTemplate =
      typeof effectiveConfig.query_template === "string"
        ? effectiveConfig.query_template.trim()
        : "";
    const seedDatatableId =
      typeof effectiveConfig.seed_datatable_id === "string"
        ? effectiveConfig.seed_datatable_id
        : "";
    if (
      operation !== "search" ||
      seedMode !== "datatable" ||
      queryTemplate ||
      !seedDatatableId
    ) {
      return;
    }
    const seedTable = datatableOptions.find(
      (table) => table.id === seedDatatableId,
    );
    if (!seedTable) return;
    const suggested = suggestedSearchQueryTemplate(seedTable.columns);
    if (!suggested) return;
    setConfig((current) => {
      if (
        typeof current.query_template === "string" &&
        current.query_template.trim()
      ) {
        return current;
      }
      return { ...current, query_template: suggested };
    });
  }, [
    effectiveConfig.operation,
    effectiveConfig.query_template,
    effectiveConfig.seed_datatable_id,
    effectiveConfig.seed_mode,
    datatableOptions,
    connectorType,
    setConfig,
  ]);
}
