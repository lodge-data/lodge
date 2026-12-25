import { defineSourceText } from "@/lib/i18n";
import { formatNumber } from "@/lib/format";
import type { ProjectTabularOntologyRun } from "@/modules/tabular-ontology/api";
import { FieldRow } from "./ui";

type IndexRun = NonNullable<ProjectTabularOntologyRun["property_index"]>;
const writes = [
  "upsert",
  "delete",
  "insert_text",
  "insert_number",
  "insert_parsed",
];

function count(value: number | undefined) {
  return value !== undefined && Number.isFinite(value) && value >= 0
    ? formatNumber(value)
    : "—";
}

function step(run: IndexRun) {
  if (run.status === "completed") return defineSourceText("Completed");
  if (run.status === "failed") return defineSourceText("Failed");
  if (run.status === "cancelled") return defineSourceText("Cancelled");
  if (run.status === "queued") return defineSourceText("Queued");
  if (run.stage === "load_entity_page")
    return defineSourceText("Reading entities");
  if (run.stage === "commit_page") return defineSourceText("Saving changes");
  return defineSourceText("Updating search");
}

/** Physical write counters include prior attempts, never distinct-value coverage. */
export function PropertyIndexProgress({
  run,
}: {
  run: IndexRun | null | undefined;
}) {
  if (!run) return null;
  const operations = run.telemetry?.property_operations;
  const sum = (
    field: "calls" | "failed_calls" | "statement_rows" | "committed_rows",
  ) => {
    if (!operations || Object.keys(operations).length === 0) return undefined;
    let total = 0;
    for (const name of writes) {
      const value = operations[name]?.[field] ?? 0;
      if (!Number.isFinite(value) || value < 0) return undefined;
      total += value;
    }
    return total;
  };
  return (
    <div className="mt-2 min-w-0 border-t border-border/40 pt-1">
      <FieldRow label={defineSourceText("Search update")}>{step(run)}</FieldRow>
      <FieldRow label={defineSourceText("Entities checked")}>
        {count(run.rows_processed)} / {count(run.rows_total)}
      </FieldRow>
      <FieldRow label={defineSourceText("Value changes processed")}>
        {count(sum("statement_rows"))}
      </FieldRow>
      <FieldRow label={defineSourceText("Value changes committed")}>
        {count(sum("committed_rows"))}
      </FieldRow>
      <details className="mt-1 min-w-0 text-xs">
        <summary className="cursor-pointer text-muted-foreground">
          {defineSourceText("Search update details")}
        </summary>
        <div className="max-h-40 overflow-auto">
          <FieldRow label={defineSourceText("Write operations attempted")}>
            {count(sum("calls"))}
          </FieldRow>
          <FieldRow label={defineSourceText("Write operations failed")}>
            {count(sum("failed_calls"))}
          </FieldRow>
          <p className="my-1 text-muted-foreground">
            {defineSourceText(
              "Totals include retries. Processed changes may be rolled back; committed changes have a confirmed save. These are write counts, not unique values. Entities advance after each batch is saved.",
            )}
          </p>
        </div>
      </details>
    </div>
  );
}
