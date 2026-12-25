import type { AssetKind } from "@/modules/workspace/api";
import {
  isStableIdLike,
  isUuidLike,
  safeGenericLocatorValue,
} from "./assetKindLocatorBuild";

export { buildLocatorSuffix } from "./assetKindLocatorBuild";

type LocatorParser = (
  search: string,
  hash: string,
) => Record<string, unknown> | null;

function normalizedHashParams(hash: string): URLSearchParams {
  return new URLSearchParams(hash.startsWith("#") ? hash.slice(1) : hash);
}

function readHashParam(hash: string, key: string): string | null {
  return normalizedHashParams(hash).get(key);
}

function parseGenericLocator(
  search: string,
  hash: string,
): Record<string, unknown> | null {
  const searchParams = new URLSearchParams(search);
  const hashParams = normalizedHashParams(hash);
  const raw = hashParams.get("locator") ?? searchParams.get("locator");
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return null;
    }
    if (!safeGenericLocatorValue(parsed)) return null;
    return parsed as Record<string, unknown>;
  } catch {
    return null;
  }
}

function parseFiniteInt(raw: string | null): number | null {
  if (raw == null) return null;
  if (!/^[0-9]+$/.test(raw)) return null;
  const n = Number(raw);
  if (!Number.isFinite(n) || !Number.isInteger(n) || n < 0) return null;
  return n;
}

const parseDocumentLocator: LocatorParser = (_search, hash) => {
  const parsed = parseFiniteInt(readHashParam(hash, "paragraph"));
  return parsed === null ? null : { paragraph_id: parsed };
};

const MAX_ROW_IDS_IN_URL = 100;

const parseDatatableLocator: LocatorParser = (_search, hash) => {
  const raw = readHashParam(hash, "rows");
  if (!raw) return null;
  const rowIds: number[] = [];
  let rowRange: [number, number] | null = null;
  for (const token of raw.split(",")) {
    if (!token) continue;
    if (token.includes("-")) {
      const parts = token.split("-");
      if (parts.length !== 2) continue;
      const start = parseFiniteInt(parts[0]);
      const end = parseFiniteInt(parts[1]);
      if (start === null || end === null || end < start) continue;
      rowRange = [start, end];
      continue;
    }
    const n = parseFiniteInt(token);
    if (n === null) continue;
    if (rowIds.length >= MAX_ROW_IDS_IN_URL) break;
    rowIds.push(n);
  }
  const result: Record<string, unknown> = {};
  if (rowIds.length > 0) result.row_ids = rowIds;
  if (rowRange !== null) result.row_range = rowRange;
  return Object.keys(result).length > 0 ? result : null;
};

const CELL_ADDRESS_RE = /^[A-Z]{1,3}[1-9][0-9]{0,6}$/;
const RANGE_RE = /^[A-Z]{1,3}[1-9][0-9]{0,6}:[A-Z]{1,3}[1-9][0-9]{0,6}$/;
const SHEET_NAME_RE = /^[A-Za-z0-9 _-]{1,32}$/;

const parseSpreadsheetLocator: LocatorParser = (_search, hash) => {
  const stripped = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!stripped) return null;
  const params = new URLSearchParams(stripped);
  const result: Record<string, unknown> = {};
  const sheet = params.get("sheet");
  if (sheet && SHEET_NAME_RE.test(sheet)) result.sheet = sheet;
  const range = params.get("range");
  if (range && RANGE_RE.test(range)) result.range = range;
  const cellsRaw = params.get("cells");
  if (cellsRaw) {
    const cells = cellsRaw.split(",").filter((c) => CELL_ADDRESS_RE.test(c));
    if (cells.length > 0) result.cell_addresses = cells;
  }
  return Object.keys(result).length > 0 ? result : null;
};

const parseNetworkLocator: LocatorParser = (search) => {
  const params = new URLSearchParams(search);
  const node = params.get("node");
  const entity = params.get("entity");
  const edge = params.get("edge");
  const pin = params.get("pin");
  const result: Record<string, unknown> = {};
  if (isStableIdLike(node)) result.node_id = node;
  if (isUuidLike(entity)) {
    if (!result.node_id) result.node_id = entity;
    result.entity_id = entity;
  }
  if (isStableIdLike(edge)) result.edge_id = edge;
  if (isUuidLike(pin)) result.pin_id = pin;
  return Object.keys(result).length > 0 ? result : null;
};

const LOCATOR_PARSERS: Partial<Record<AssetKind, LocatorParser>> = {
  document: parseDocumentLocator,
  file: parseGenericLocator,
  document_workspace: parseDocumentLocator,
  datatable: parseDatatableLocator,
  spreadsheet_workspace: parseSpreadsheetLocator,
  network_workspace: parseNetworkLocator,
};

export function parseLocatorFromUrl(
  kind: AssetKind,
  search: string,
  hash: string,
): Record<string, unknown> | null {
  return (
    LOCATOR_PARSERS[kind]?.(search, hash) ?? parseGenericLocator(search, hash)
  );
}
