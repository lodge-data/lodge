import type { StaleMaterializationRow } from "./types";
import { defineSourceText, getActiveLocale } from "@/lib/i18n";

export function formatDateTime(value: string) {
  return new Date(value).toLocaleString(getActiveLocale());
}

export function formatDuration(seconds: number | null) {
  if (seconds === null) return "n/a";
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

export function humanizeIdentifier(value: string) {
  return value
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function formatAssetKey(value: string) {
  return getAssetRuntimeProfile(value).name;
}

export function formatAssetDisplay(
  name: string | null,
  kindOrFallback: string,
) {
  if (name && !isUuid(name)) return name;
  return humanizeIdentifier(kindOrFallback);
}

export function shortId(value: string | null) {
  if (!value) return "none";
  return value.length > 12 ? value.slice(0, 8) : value;
}

export function isUuid(value: string) {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
    value,
  );
}

export function formatPartitionLabel(value: string | null) {
  if (!value) return defineSourceText("Whole asset");
  if (isUuid(value)) return defineSourceText("Document or table partition {value0}", { value0: shortId(value) });
  return value;
}

export function explainExecutionError(error: string | null) {
  if (!error) return null;
  if (error.includes("No module named 'pyarrow.parquet'")) {
    return defineSourceText("The worker is missing the PyArrow parquet dependency. Restart it with the backend requirements installed.");
  }
  if (error.includes("SSL validation failed") && error.includes("[Errno 2]")) {
    return defineSourceText("Object storage could not be read because the local TLS certificate file is missing or misconfigured.");
  }
  if (error.includes("object not found") || error.includes("NoSuchKey")) {
    return defineSourceText("The referenced object is missing from object storage. Re-ingest or restore the source file before retrying.");
  }
  if (error.includes("ontology disabled")) {
    return defineSourceText("Ontology extraction is intentionally disabled for this dataset, so this job should not be retried.");
  }
  return error.length > 120
    ? defineSourceText("The job failed with a technical error. Open details for the exact message.")
    : error;
}

export function getAssetRuntimeProfile(assetKey: string) {
  const profiles: Record<
    string,
    { name: string; purpose: string; scope: string }
  > = {
    datatable: {
      name: defineSourceText("Data table profile"),
      purpose:
        defineSourceText("Keeps each data table's column list, row count, and storage metadata current."),
      scope: defineSourceText("Runs per data table."),
    },
    "document.chunks": {
      name: defineSourceText("Document text extraction"),
      purpose:
        defineSourceText("Maintains searchable text chunks extracted from uploaded documents."),
      scope: defineSourceText("Runs per document."),
    },
    "document.vectors": {
      name: defineSourceText("Document search index"),
      purpose:
        defineSourceText("Maintains embeddings used by semantic document search and agent retrieval."),
      scope: defineSourceText("Runs per document after text extraction."),
    },
    entities: {
      name: defineSourceText("Document ontology extraction"),
      purpose:
        defineSourceText("Extracts entities and relationships from document text for ontology workflows."),
      scope: defineSourceText("Runs per document after text extraction."),
    },
    network_graph_projection: {
      name: defineSourceText("Network graph projection"),
      purpose: defineSourceText("Builds the derived graph data used by network workspaces."),
      scope: defineSourceText("Runs per network project."),
    },
    network_mapping: {
      name: defineSourceText("Network mapping intake"),
      purpose:
        defineSourceText("Maintains network mapping records produced by ingestion or workspace actions."),
      scope: defineSourceText("Runs per network mapping."),
    },
    schema_snapshot: {
      name: defineSourceText("Table schema snapshot"),
      purpose:
        defineSourceText("Captures data table schema changes so downstream table workflows stay aligned."),
      scope: defineSourceText("Runs per data table after the table profile updates."),
    },
    tabular_agent_entities: {
      name: defineSourceText("Table ontology extraction"),
      purpose: defineSourceText("Extracts ontology-ready entities from structured table data."),
      scope: defineSourceText("Runs per table selected for tabular ontology work."),
    },
    tabular_ontology: {
      name: defineSourceText("Table ontology projection"),
      purpose: defineSourceText("Builds ontology projections from configured tabular mappings."),
      scope: defineSourceText("Runs per tabular ontology mapping."),
    },
  };
  return (
    profiles[assetKey] ?? {
      name: humanizeIdentifier(assetKey.replace(/^asset[:/]/, "")),
      purpose: defineSourceText("Maintains a registered compute output in the asset graph."),
      scope: defineSourceText("Runs when its inputs or schedule require it."),
    }
  );
}

export function groupStaleMaterializations(rows: StaleMaterializationRow[]) {
  const grouped = new Map<
    string,
    { row: StaleMaterializationRow; count: number }
  >();
  for (const row of rows) {
    const key = [
      row.asset_kind,
      row.asset_id,
      row.repair_asset_key,
      row.repair_partition_key,
    ].join(":");
    const existing = grouped.get(key);
    if (existing) {
      existing.count += 1;
    } else {
      grouped.set(key, { row, count: 1 });
    }
  }
  return Array.from(grouped.values());
}

export function formatMinutes(minutes: number | null): string {
  if (minutes === null) return "None";
  if (minutes % 1440 === 0) {
    const days = minutes / 1440;
    return defineSourceText("{count, plural, one {# day} other {# days}}", {
      count: days,
    });
  }
  if (minutes % 60 === 0) {
    const hours = minutes / 60;
    return defineSourceText("{count, plural, one {# hour} other {# hours}}", {
      count: hours,
    });
  }
  return `${minutes} min`;
}
