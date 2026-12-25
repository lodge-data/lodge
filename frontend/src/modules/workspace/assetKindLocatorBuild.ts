import type { AssetKind } from "@/modules/workspace/api";
import type { AssetLocatorPayload } from "@/modules/workspace/assetLocators";

type LocatorBuilder = (locator: AssetLocatorPayload) => string;

const HANDLER_DIRECT_KEYS: Partial<Record<string, readonly string[]>> = {
  document: ["paragraph_id"],
  document_workspace: ["paragraph_id"],
  datatable: ["row_ids", "row_range"],
  spreadsheet_workspace: ["sheet", "range", "cell_addresses"],
  network_workspace: ["node_id", "entity_id", "edge_id", "pin_id"],
};

const LOCATOR_CONTRACT_KEYS: Partial<Record<string, readonly string[]>> = {
  connector: [
    "stream",
    "table_name",
    "sync_id",
    "run_id",
    "record_id",
    "batch_id",
    "json_pointer",
  ],
  entity: [
    "property",
    "properties",
    "relationship_id",
    "relationship_property",
  ],
  datatable: [
    "row_ids",
    "row_range",
    "row_key",
    "identity",
    "column",
    "columns",
    "cell",
    "transaction_id",
    "table_index",
  ],
  document: [
    "paragraph_id",
    "chunk_id",
    "chunk_index",
    "element_id",
    "page_number",
    "start_offset",
    "end_offset",
    "workspace_path",
    "workspace_document_id",
    "sheet_name",
    "sheet_index",
    "table_index",
    "json_pointer",
  ],
  file: [
    "surface",
    "filename",
    "start_byte",
    "end_byte",
    "page_number",
    "json_pointer",
  ],
  video: ["start_seconds", "end_seconds", "annotation_id", "surface"],
  video_workspace: ["start_seconds", "end_seconds", "annotation_id", "surface"],
  document_workspace: [
    "paragraph_id",
    "chunk_id",
    "chunk_index",
    "element_id",
    "page_number",
    "start_offset",
    "end_offset",
    "workspace_path",
    "workspace_document_id",
    "sheet_name",
    "sheet_index",
    "table_index",
    "json_pointer",
  ],
  tabular_ontology_mapping: [
    "mapping_id",
    "profile_id",
    "source_column",
    "target_property",
    "relationship_type",
    "rule_id",
  ],
  network_graph_projection: ["projection_id", "entity_id", "node_id", "edge_id"],
  network_mapping: [
    "node_table",
    "edge_table",
    "node_id",
    "edge_id",
    "column",
    "columns",
    "rule_id",
  ],
  network_workspace: ["node_id", "entity_id", "edge_id", "pin_id"],
  spreadsheet_workspace: ["sheet", "range", "cell_addresses"],
  published_dataset: ["section", "fragment_id", "page_number"],
  transform: ["input_name", "output_name", "step"],
  conversation: [
    "message_id",
    "turn_index",
    "tool_call_id",
    "claim_id",
    "start_offset",
    "end_offset",
  ],
};

export function safeGenericLocatorValue(value: unknown): boolean {
  if (value == null) return true;
  if (typeof value === "string") {
    if (value.length > 512 || value.includes("<") || value.includes(">")) {
      return false;
    }
    return Array.from(value).every((char) => char.charCodeAt(0) >= 32);
  }
  if (typeof value === "number") return Number.isFinite(value);
  if (typeof value === "boolean") return true;
  if (Array.isArray(value)) {
    return value.length <= 100 && value.every(safeGenericLocatorValue);
  }
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    return (
      entries.length <= 32 &&
      entries.every(
        ([key, child]) =>
          /^[A-Za-z0-9_-]{1,64}$/.test(key) && safeGenericLocatorValue(child),
      )
    );
  }
  return false;
}

export function buildGenericLocatorSuffix(
  locator: AssetLocatorPayload,
): string {
  if (!locator || typeof locator !== "object") return "";
  const entries = Object.entries(locator as Record<string, unknown>);
  if (entries.length === 0) return "";
  if (
    !entries.every(
      ([key, value]) =>
        /^[A-Za-z0-9_-]{1,64}$/.test(key) && safeGenericLocatorValue(value),
    )
  ) {
    return "";
  }
  const params = new URLSearchParams();
  params.set("locator", JSON.stringify(locator));
  return `#${params.toString()}`;
}

export function isUuidLike(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
      value,
    )
  );
}

export function isStableIdLike(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value.length <= 128 &&
    /^[A-Za-z0-9_-]+$/.test(value)
  );
}

const MAX_ROW_IDS_IN_URL = 100;
const CELL_ADDRESS_RE = /^[A-Z]{1,3}[1-9][0-9]{0,6}$/;
const RANGE_RE = /^[A-Z]{1,3}[1-9][0-9]{0,6}:[A-Z]{1,3}[1-9][0-9]{0,6}$/;
const SHEET_NAME_RE = /^[A-Za-z0-9 _-]{1,32}$/;

const buildDocumentLocator: LocatorBuilder = (locator) => {
  if (!locator || typeof locator !== "object") return "";
  const paragraphId = (locator as { paragraph_id?: unknown }).paragraph_id;
  if (typeof paragraphId === "number" && Number.isFinite(paragraphId)) {
    return `#paragraph=${paragraphId}`;
  }
  return "";
};

const buildDatatableLocator: LocatorBuilder = (locator) => {
  if (!locator || typeof locator !== "object") return "";
  const rowIds = (locator as { row_ids?: unknown }).row_ids;
  const rowRange = (locator as { row_range?: unknown }).row_range;
  const tokens: string[] = [];
  if (Array.isArray(rowIds)) {
    for (const r of rowIds) {
      if (tokens.length >= MAX_ROW_IDS_IN_URL) break;
      if (typeof r === "number" && Number.isInteger(r) && r >= 0) {
        tokens.push(String(r));
      }
    }
  }
  if (
    Array.isArray(rowRange) &&
    rowRange.length === 2 &&
    typeof rowRange[0] === "number" &&
    Number.isInteger(rowRange[0]) &&
    rowRange[0] >= 0 &&
    typeof rowRange[1] === "number" &&
    Number.isInteger(rowRange[1]) &&
    rowRange[1] >= rowRange[0]
  ) {
    tokens.push(`${rowRange[0]}-${rowRange[1]}`);
  }
  return tokens.length > 0 ? `#rows=${tokens.join(",")}` : "";
};

const buildSpreadsheetLocator: LocatorBuilder = (locator) => {
  if (!locator || typeof locator !== "object") return "";
  const sheet = (locator as { sheet?: unknown }).sheet;
  const range = (locator as { range?: unknown }).range;
  const cellAddresses = (locator as { cell_addresses?: unknown })
    .cell_addresses;
  const params = new URLSearchParams();
  if (typeof sheet === "string" && SHEET_NAME_RE.test(sheet)) {
    params.set("sheet", sheet);
  }
  if (typeof range === "string" && RANGE_RE.test(range)) {
    params.set("range", range);
  }
  if (Array.isArray(cellAddresses)) {
    const validCells = cellAddresses.filter(
      (c): c is string => typeof c === "string" && CELL_ADDRESS_RE.test(c),
    );
    if (validCells.length > 0) params.set("cells", validCells.join(","));
  }
  const query = params.toString();
  return query ? `#${query}` : "";
};

const buildNetworkLocator: LocatorBuilder = (locator) => {
  if (!locator || typeof locator !== "object") return "";
  const nodeId = (locator as { node_id?: unknown }).node_id;
  const entityId = (locator as { entity_id?: unknown }).entity_id;
  const edgeId = (locator as { edge_id?: unknown }).edge_id;
  const pinId = (locator as { pin_id?: unknown }).pin_id;
  const params = new URLSearchParams();
  if (isStableIdLike(nodeId)) {
    params.set("node", nodeId);
  } else if (isUuidLike(entityId)) {
    params.set("node", entityId);
  }
  if (isUuidLike(entityId)) params.set("entity", entityId);
  if (isStableIdLike(edgeId)) params.set("edge", edgeId);
  if (isUuidLike(pinId)) params.set("pin", pinId);
  const query = params.toString();
  return query ? `?${query}` : "";
};

const LOCATOR_BUILDERS: Partial<Record<AssetKind, LocatorBuilder>> = {
  document: buildDocumentLocator,
  file: buildGenericLocatorSuffix,
  document_workspace: buildDocumentLocator,
  datatable: buildDatatableLocator,
  spreadsheet_workspace: buildSpreadsheetLocator,
  network_workspace: buildNetworkLocator,
};

export function buildLocatorSuffix(
  kind: AssetKind,
  locator: AssetLocatorPayload,
): string {
  const specific = LOCATOR_BUILDERS[kind]?.(locator) ?? "";
  if (!locator || typeof locator !== "object") return "";
  const locatorKeys = Object.keys(locator as Record<string, unknown>);
  const directKeys = HANDLER_DIRECT_KEYS[kind] ?? [];
  if (specific) {
    const hasOnlyDirectKeys =
      locatorKeys.length > 0 &&
      locatorKeys.every((key) => directKeys.includes(key));
    if (hasOnlyDirectKeys) return specific;
    return buildGenericLocatorSuffix(locator) || specific;
  }
  if (locatorKeys.some((key) => directKeys.includes(key))) return "";
  const contractKeys = LOCATOR_CONTRACT_KEYS[kind] ?? [];
  if (
    contractKeys.length === 0 ||
    !locatorKeys.every((key) => contractKeys.includes(key))
  ) {
    return "";
  }
  return buildGenericLocatorSuffix(locator);
}
