import { defineSourceText } from "@/lib/i18n";
import { formatBytes } from "@/lib/format";

import { outputHref } from "./managedPipelineUi";

/** Output roles the ontology operation propose/execute/report nodes
 *  declare on their ``_run_rows`` bundles (backend
 *  ontology_operation_helpers.py). Newer runs carry display fields
 *  inline; older stored outputs only have ids, so card rendering falls
 *  back to the project vocabulary or the id. */
const FUNCTION_RUN_ROLES = new Set([
  "ontology_operation_runs",
  "ontology_operation_results",
  "ontology_operation_report",
]);

export function isOperationRunOutput(asset: Record<string, unknown>): boolean {
  return typeof asset.role === "string" && FUNCTION_RUN_ROLES.has(asset.role);
}

export interface PipelineOutputPreview {
  kind: "table" | "document";
  label: string;
  href: string | null;
  asset: Record<string, unknown>;
  projectId?: string;
  runId?: string;
  nodeKey?: string;
  outputIndex?: number;
  rowCount: number | null;
  rows: Array<Record<string, unknown>>;
  columns: string[];
  text?: string;
  truncated: boolean;
  /** The output is a table a live run keeps appending to. */
  live?: boolean;
}

/** True when a run node belongs to a live run: its tables keep getting rows. */
export function isLiveRunNode(
  runNode: { counts?: Record<string, unknown> | null } | null | undefined,
): boolean {
  const counts = runNode?.counts ?? {};
  return typeof counts.stream_window === "number" || "live_window" in counts;
}

export function markLive(
  preview: PipelineOutputPreview | null,
  live: boolean,
): PipelineOutputPreview | null {
  return preview && live && preview.kind === "table"
    ? { ...preview, live: true }
    : preview;
}

export function previewablePipelineOutputs(
  outputAssets: Array<Record<string, unknown>>,
  projectId?: string,
  runId?: string,
  nodeKey?: string,
): PipelineOutputPreview[] {
  return outputAssets.flatMap(
    (asset, index) => previewablePipelineOutput(asset, index, projectId, runId, nodeKey) ?? [],
  );
}

export function previewablePipelineOutput(
  asset: Record<string, unknown>,
  index = 0,
  projectId?: string,
  runId?: string,
  nodeKey?: string,
): PipelineOutputPreview | null {
  const href = projectId ? outputHref(projectId, asset) : null;
  const locator = {
    ...(projectId ? { projectId } : {}),
    ...(runId && nodeKey ? { runId, nodeKey, outputIndex: index } : {}),
  };
  if (asset.asset_kind === "file" && runId && nodeKey) {
    const filePreviewText = typeof asset.preview_text === "string" ? asset.preview_text : "";
    return documentPreview(
      asset,
      index,
      href,
      locator,
      filePreviewText,
      asset.preview_truncated === true,
    );
  }
  if (asset.asset_kind === "document_workspace" && asset.materialized !== false) {
    return documentPreview(asset, index, href, locator, "", false);
  }
  if (asset.asset_kind === "datatable") {
    return tablePreview(asset, index, href, locator, runId, nodeKey);
  }
  const previewText =
    typeof asset.preview_text === "string"
      ? asset.preview_text
      : typeof asset.text_preview === "string"
        ? asset.text_preview
        : "";
  if (previewText.trim()) {
    return documentPreview(
      asset,
      index,
      href,
      locator,
      previewText,
      asset.preview_truncated === true,
    );
  }
  if (asset.asset_kind === "document") {
    return documentPreview(asset, index, href, locator, documentOutputSummary(asset), false);
  }
  return tablePreview(asset, index, href, locator, runId, nodeKey);
}

function documentPreview(
  asset: Record<string, unknown>,
  index: number,
  href: string | null,
  locator: { projectId?: string; runId?: string; nodeKey?: string; outputIndex?: number },
  text: string,
  truncated: boolean,
): PipelineOutputPreview {
  return {
    kind: "document",
    label: outputPreviewLabel(asset, index),
    href,
    asset,
    ...locator,
    rowCount: null,
    rows: [],
    columns: [],
    text,
    truncated,
  };
}

function tablePreview(
  asset: Record<string, unknown>,
  index: number,
  href: string | null,
  locator: { projectId?: string; runId?: string; nodeKey?: string; outputIndex?: number },
  runId?: string,
  nodeKey?: string,
): PipelineOutputPreview | null {
  const rows = Array.isArray(asset.preview_rows)
    ? asset.preview_rows.filter(isRecord)
    : Array.isArray(asset.rows)
      ? asset.rows.filter(isRecord)
      : [];
  const columns = Array.isArray(asset.preview_columns)
    ? asset.preview_columns.filter((column): column is string => typeof column === "string")
    : columnsFromRows(rows);
  const rowCount = tableRowCount(asset);
  if (
    rows.length === 0 &&
    columns.length === 0 &&
    rowCount === null &&
    !(asset.asset_kind === "datatable" && hasTableDownloadId(asset) && runId && nodeKey)
  ) {
    return null;
  }
  return {
    kind: "table",
    label: outputPreviewLabel(asset, index),
    href,
    asset,
    ...locator,
    rowCount,
    rows,
    columns,
    truncated: asset.preview_truncated === true,
  };
}

function outputPreviewLabel(asset: Record<string, unknown>, index: number): string {
  const metadata = isRecord(asset.metadata) ? asset.metadata : null;
  return typeof asset.display_name === "string" && asset.display_name.trim()
    ? asset.display_name
    : typeof asset.filename === "string" && asset.filename.trim()
      ? asset.filename
      : typeof metadata?.display_name === "string" && metadata.display_name.trim()
        ? metadata.display_name
      : typeof asset.role === "string" && asset.role.trim()
        ? asset.role
        : defineSourceText("Output {value0}", { value0: index + 1 });
}

function hasTableDownloadId(asset: Record<string, unknown>): boolean {
  return typeof asset.asset_id === "string" || typeof asset.source_asset_id === "string";
}

function tableRowCount(asset: Record<string, unknown>): number | null {
  if (typeof asset.row_count === "number") return asset.row_count;
  const metadata = isRecord(asset.metadata) ? asset.metadata : null;
  if (typeof metadata?.row_count === "number") return metadata.row_count;
  if (typeof metadata?.rows === "number") return metadata.rows;
  return null;
}

function documentOutputSummary(asset: Record<string, unknown>): string {
  const filename =
    typeof asset.filename === "string"
      ? asset.filename
      : defineSourceText("Generated document");
  const contentType =
    typeof asset.content_type === "string" ? asset.content_type : "application/octet-stream";
  const sizeBytes = typeof asset.size_bytes === "number" ? asset.size_bytes : null;
  const sizeText =
    sizeBytes === null ? defineSourceText("Unknown size") : formatBytes(sizeBytes);
  return [
    filename,
    "",
    defineSourceText("This run produced a binary document output."),
    defineSourceText("Type: {contentType}", { contentType }),
    defineSourceText("Size: {size}", { size: sizeText }),
  ].join("\n");
}

export function columnsFromRows(rows: Array<Record<string, unknown>>): string[] {
  const seen = new Set<string>();
  const columns: string[] = [];
  for (const row of rows) {
    for (const key of Object.keys(row)) {
      if (seen.has(key)) continue;
      seen.add(key);
      columns.push(key);
    }
  }
  return columns;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
