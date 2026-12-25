import type { AssetKind } from "@/modules/workspace/api";
import {
  isPositiveInt,
  jsonFallback,
  pushRowKeyPart,
  pushShortId,
  pushSpanPart,
  pushStringPart,
} from "./assetLocatorFormatHelpers";
import { formatOntologyLocator, type OntologyLocator } from "./ontologyAssetLocator";

export type DocumentLocator = {
  paragraph_id?: number;
  chunk_id?: string;
  chunk_index?: number;
  element_id?: string;
  page_number?: number;
  start_offset?: number;
  end_offset?: number;
  workspace_path?: string;
  workspace_document_id?: string;
  json_pointer?: string;
};

export type DataTableLocator = {
  row_ids?: number[];
  row_range?: [number, number];
  row_key?: string;
  identity?: Record<string, unknown>;
  column?: string;
  columns?: string[];
  cell?: { row_id?: number; row_key?: string; column: string };
  transaction_id?: string;
};

export type EntityLocator = {
  property?: string;
  properties?: string[];
  relationship_id?: string;
  relationship_property?: string;
};

export type ConnectorLocator = {
  stream?: string;
  table_name?: string;
  sync_id?: string;
  run_id?: string;
  record_id?: string;
  batch_id?: string;
  json_pointer?: string;
};

export type TabularOntologyMappingLocator = {
  mapping_id?: string;
  profile_id?: string;
  source_column?: string;
  target_property?: string;
  relationship_type?: string;
  rule_id?: string;
};

export type NetworkGraphProjectionLocator = {
  projection_id?: string;
  entity_id?: string;
  node_id?: string;
  edge_id?: string;
};

export type NetworkMappingLocator = {
  node_table?: string;
  edge_table?: string;
  node_id?: string;
  edge_id?: string;
  column?: string;
  columns?: string[];
  rule_id?: string;
};

export type NetworkLocator = {
  node_id?: string;
  entity_id?: string;
  edge_id?: string;
  pin_id?: string;
};

export type SpreadsheetLocator = {
  sheet?: string;
  range?: string;
  cell_addresses?: string[];
};

export type PublicationLocator = {
  section?: string;
  fragment_id?: string;
  page_number?: number;
};

export type TransformLocator = {
  input_name?: string;
  output_name?: string;
  step?: string;
};

export type ConversationLocator = {
  message_id?: string;
  turn_index?: number;
  tool_call_id?: string;
  claim_id?: string;
  start_offset?: number;
  end_offset?: number;
};

export type VideoLocator = {
  start_seconds?: number;
  end_seconds?: number;
  annotation_id?: string;
  surface?: "player" | "timeline" | "transcript";
};

export type AssetLocator =
  | ConnectorLocator
  | DocumentLocator
  | DataTableLocator
  | EntityLocator
  | TabularOntologyMappingLocator
  | NetworkGraphProjectionLocator
  | NetworkMappingLocator
  | NetworkLocator
  | SpreadsheetLocator
  | OntologyLocator
  | PublicationLocator
  | TransformLocator
  | ConversationLocator
  | VideoLocator;

export type AssetLocatorPayload =
  | AssetLocator
  | Record<string, unknown>
  | null
  | undefined;

export function formatLocatorBreadcrumb(
  kind: AssetKind | string,
  locator: Record<string, unknown> | null | undefined,
): string | null {
  if (!locator || typeof locator !== "object") return null;
  switch (kind) {
    case "connector":
      return formatConnectorLocator(locator);
    case "document":
    case "document_workspace":
      return formatDocumentLocator(locator);
    case "datatable":
      return formatDataTableLocator(locator);
    case "entity":
      return formatEntityLocator(locator);
    case "tabular_ontology_mapping":
      return formatTabularOntologyMappingLocator(locator);
    case "network_graph_projection":
      return formatNetworkGraphProjectionLocator(locator);
    case "network_mapping":
      return formatNetworkMappingLocator(locator);
    case "network_workspace":
      return formatNetworkLocator(locator);
    case "spreadsheet_workspace":
      return formatSpreadsheetLocator(locator);
    case "ontology_workspace":
      return formatOntologyLocator(locator);
    case "published_dataset":
      return formatPublicationLocator(locator);
    case "transform":
      return formatTransformLocator(locator);
    case "conversation":
    case "chat":
      return formatConversationLocator(locator);
    case "video":
    case "video_workspace":
      return formatVideoLocator(locator);
    default:
      return jsonFallback(locator);
  }
}

function formatVideoLocator(locator: Record<string, unknown>): string | null {
  const start = locator.start_seconds;
  const end = locator.end_seconds;
  if (typeof start === "number" && Number.isFinite(start) && start >= 0) {
    const range = typeof end === "number" && Number.isFinite(end) && end >= start
      ? `${start.toFixed(1)}–${end.toFixed(1)}s`
      : `${start.toFixed(1)}s`;
    return `Video > ${range}`;
  }
  return jsonFallback(locator);
}

function formatConnectorLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Connector"];
  pushStringPart(parts, locator.stream, "stream");
  pushStringPart(parts, locator.table_name, "table");
  pushStringPart(parts, locator.record_id, "record");
  pushStringPart(parts, locator.batch_id, "batch");
  pushShortId(parts, "sync", locator.sync_id);
  pushShortId(parts, "run", locator.run_id);
  pushStringPart(parts, locator.json_pointer, "JSON");
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatDocumentLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Document"];
  pushStringPart(parts, locator.workspace_path);
  if (isPositiveInt(locator.page_number, 1)) {
    parts.push(`page ${locator.page_number}`);
  }
  if (isPositiveInt(locator.paragraph_id)) {
    parts.push(`paragraph ${locator.paragraph_id}`);
  }
  if (isPositiveInt(locator.chunk_index)) {
    parts.push(`chunk ${locator.chunk_index}`);
  }
  pushShortId(parts, "chunk", locator.chunk_id);
  pushStringPart(parts, locator.element_id, "element");
  pushStringPart(parts, locator.json_pointer, "JSON");
  pushSpanPart(parts, locator);
  if (parts.length === 1)
    pushShortId(parts, "attachment", locator.workspace_document_id);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatDataTableLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Table"];
  const cell = locator.cell;
  if (cell && typeof cell === "object") {
    const c = cell as Record<string, unknown>;
    const row = isPositiveInt(c.row_id) ? c.row_id : c.row_key;
    if (row !== undefined) parts.push(`row ${String(row)}`);
    pushStringPart(parts, c.column);
    return parts.length > 1 ? parts.join(" > ") : null;
  }
  const rowIds = Array.isArray(locator.row_ids)
    ? locator.row_ids.filter((v): v is number => isPositiveInt(v))
    : [];
  if (rowIds.length === 1) parts.push(`row ${rowIds[0]}`);
  if (rowIds.length > 1) parts.push(`${rowIds.length} rows`);
  const rowRange = locator.row_range;
  if (
    Array.isArray(rowRange) &&
    rowRange.length === 2 &&
    isPositiveInt(rowRange[0]) &&
    isPositiveInt(rowRange[1])
  ) {
    parts.push(`rows ${rowRange[0]}-${rowRange[1]}`);
  }
  if (rowIds.length === 0) pushRowKeyPart(parts, locator.row_key);
  pushStringPart(parts, locator.column);
  const columns = Array.isArray(locator.columns)
    ? locator.columns.filter(
        (v): v is string => typeof v === "string" && v.length > 0,
      )
    : [];
  if (columns.length === 1) parts.push(columns[0]);
  if (columns.length > 1) parts.push(`${columns.length} columns`);
  pushStringPart(parts, locator.layer_id, "layer");
  pushStringPart(parts, locator.feature_id, "feature");
  pushShortId(parts, "snapshot", locator.transaction_id);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatEntityLocator(locator: Record<string, unknown>): string | null {
  const parts = ["Entity"];
  pushStringPart(parts, locator.property);
  const properties = Array.isArray(locator.properties)
    ? locator.properties.filter(
        (v): v is string => typeof v === "string" && v.length > 0,
      )
    : [];
  if (properties.length === 1) parts.push(properties[0]);
  if (properties.length > 1) parts.push(`${properties.length} properties`);
  pushShortId(parts, "relationship", locator.relationship_id);
  pushStringPart(parts, locator.relationship_property);
  return parts.length > 1 ? parts.join(" > ") : null;
}

function formatTabularOntologyMappingLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Ontology mapping"];
  pushStringPart(parts, locator.source_column, "column");
  pushStringPart(parts, locator.target_property, "property");
  pushStringPart(parts, locator.relationship_type, "relationship");
  pushStringPart(parts, locator.rule_id, "rule");
  pushShortId(parts, "mapping", locator.mapping_id);
  pushShortId(parts, "profile", locator.profile_id);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatNetworkGraphProjectionLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Network projection"];
  pushShortId(parts, "entity", locator.entity_id);
  pushStringPart(parts, locator.node_id, "node");
  pushStringPart(parts, locator.edge_id, "edge");
  pushShortId(parts, "projection", locator.projection_id);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatNetworkMappingLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Network mapping"];
  pushStringPart(parts, locator.node_id, "node");
  pushStringPart(parts, locator.edge_id, "edge");
  pushStringPart(parts, locator.column, "column");
  const columns = Array.isArray(locator.columns)
    ? locator.columns.filter(
        (v): v is string => typeof v === "string" && v.length > 0,
      )
    : [];
  if (columns.length === 1) parts.push(columns[0]);
  if (columns.length > 1) parts.push(`${columns.length} columns`);
  pushStringPart(parts, locator.rule_id, "rule");
  pushShortId(parts, "node table", locator.node_table);
  pushShortId(parts, "edge table", locator.edge_table);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatNetworkLocator(locator: Record<string, unknown>): string | null {
  for (const [key, label] of [
    ["node_id", "node"],
    ["entity_id", "entity"],
    ["edge_id", "edge"],
    ["pin_id", "pin"],
  ] as const) {
    if (typeof locator[key] === "string")
      return `Graph > selected ${label}`;
  }
  return jsonFallback(locator);
}

function formatSpreadsheetLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Spreadsheet"];
  pushStringPart(parts, locator.sheet);
  pushStringPart(parts, locator.range);
  const cells = Array.isArray(locator.cell_addresses)
    ? locator.cell_addresses.filter(
        (v): v is string => typeof v === "string" && v.length > 0,
      )
    : [];
  if (cells.length === 1) parts.push(cells[0]);
  if (cells.length > 1) parts.push(`${cells.length} cells`);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatPublicationLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Publication"];
  pushStringPart(parts, locator.section);
  if (isPositiveInt(locator.page_number, 1))
    parts.push(`page ${locator.page_number}`);
  pushStringPart(parts, locator.fragment_id, "fragment");
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatTransformLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Transform"];
  pushStringPart(parts, locator.step);
  pushStringPart(parts, locator.input_name);
  pushStringPart(parts, locator.output_name);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}

function formatConversationLocator(
  locator: Record<string, unknown>,
): string | null {
  const parts = ["Chat"];
  pushShortId(parts, "message", locator.message_id);
  if (isPositiveInt(locator.turn_index))
    parts.push(`turn ${locator.turn_index}`);
  pushShortId(parts, "tool call", locator.tool_call_id);
  pushStringPart(parts, locator.claim_id, "claim");
  pushSpanPart(parts, locator);
  return parts.length > 1 ? parts.join(" > ") : jsonFallback(locator);
}
