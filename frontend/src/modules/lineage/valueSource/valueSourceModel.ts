import type { AssetLocatorPayload } from "@/modules/workspace/assetLocators";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type {
  PropertyDocumentCitation,
  PropertyProvenanceRecord,
} from "@/modules/network-analysis/types";
import type { AssetTraceResponse } from "../api";

/** Where one stored value was read from: a table row, a document passage,
 *  a manual edit. */
export interface ValueSource {
  key: string;
  kind: string;
  id: string;
  name: string | null;
  /** The identity the source row was matched on, as "email: a@b.co". */
  identity: string | null;
  columns: string[];
  href: string | null;
  /** The table row key, when the source is a table row. */
  rowKey: string | null;
  /** The table version the row was read from, when provenance names it. */
  transactionId: string | null;
  /** The mapping that read the row, when provenance names one. */
  mappingId: string | null;
  /** When the value was written from this source. */
  writtenAt: string | null;
  /** The page and quote, when the value was asserted from a document. */
  citation: PropertyDocumentCitation | null;
  /** Which value this source recorded (sources that agree share it), when
   *  provenance names one. */
  fingerprint: string | null;
  /** The source recorded an earlier value that has since been replaced. */
  superseded: boolean;
}

/** The asset page a provenance record's source opens on, at its locator. */
export function provenanceSourceHref(
  projectId: string | null | undefined,
  record: Pick<PropertyProvenanceRecord, "source">,
): string | null {
  if (!projectId || !record.source.kind || !record.source.id) return null;
  return sourceHref(
    projectId,
    record.source.kind,
    record.source.id,
    record.source.locator,
  );
}

function sourceHref(
  projectId: string,
  kind: string,
  id: string,
  locator: Record<string, unknown> | null,
): string | null {
  const meta = getAssetKindMeta(kind);
  const build = meta.locationPath ?? meta.detailPath;
  try {
    return build(projectId, id, locator as AssetLocatorPayload);
  } catch {
    return null;
  }
}

function scalarText(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean")
    return String(value);
  return null;
}

/** "email: a@b.co, school: Ridge" from a source row's identity values. */
export function identityText(
  values: Record<string, unknown> | null,
): string | null {
  if (!values) return null;
  const parts = Object.entries(values)
    .filter(([name]) => !name.startsWith("_"))
    .map(([name, value]) => {
      const text = scalarText(value);
      return text === null ? null : `${name}: ${text}`;
    })
    .filter((part): part is string => part !== null);
  return parts.length ? parts.join(", ") : null;
}

function traceNames(trace: AssetTraceResponse): Map<string, string> {
  const names = new Map<string, string>();
  for (const node of trace.nodes) {
    if (node.name) names.set(`${node.kind}:${node.id}`, node.name);
  }
  return names;
}

/** Collects sources once each, keyed by asset and locator. */
function sourceCollector(trace: AssetTraceResponse, projectId: string | null) {
  const names = traceNames(trace);
  const sources = new Map<string, ValueSource>();
  return {
    add(
      kind: string,
      id: string,
      locator: Record<string, unknown> | null,
      rest: Pick<
        ValueSource,
        | "identity"
        | "columns"
        | "mappingId"
        | "writtenAt"
        | "citation"
        | "transactionId"
        | "fingerprint"
        | "superseded"
      >,
    ) {
      const location = {
        ...locator,
        ...(rest.columns.length ? { columns: rest.columns } : {}),
        ...(rest.transactionId ? { transaction_id: rest.transactionId } : {}),
      };
      const key = `${kind}:${id}:${JSON.stringify(location)}`;
      if (sources.has(key)) return;
      sources.set(key, {
        key,
        kind,
        id,
        name: names.get(`${kind}:${id}`) ?? null,
        href: projectId ? sourceHref(projectId, kind, id, location) : null,
        rowKey: scalarText(
          locator?.row_key ??
            (locator?.cell as { row_key?: unknown } | undefined)?.row_key,
        ),
        ...rest,
      });
    },
    list: () => [...sources.values()],
  };
}

/** The distinct sources of a property's provenance records, newest first,
 *  named from the value's upstream trace. */
export function sourcesFromProvenance(
  records: readonly PropertyProvenanceRecord[],
  projectId: string | null,
  trace: AssetTraceResponse,
): ValueSource[] {
  const sources = sourceCollector(trace, projectId);
  for (const record of records) {
    const { kind, id, locator } = record.source;
    if (!kind || !id) continue;
    sources.add(kind, id, locator ?? null, {
      identity: identityText(record.identity_values),
      columns: record.source_columns,
      mappingId: record.mapping_id,
      writtenAt: record.created_at,
      citation: record.citation ?? null,
      transactionId: record.source_transaction_id,
      fingerprint: record.value_fingerprint || null,
      superseded: record.status !== "active",
    });
  }
  return sources.list();
}

/** The sources a trace's first hop cites, for a value with no property
 *  (an entity or relationship itself). */
export function sourcesFromTrace(
  trace: AssetTraceResponse,
  projectId: string | null,
): ValueSource[] {
  const sources = sourceCollector(trace, projectId);
  for (const edge of trace.edges) {
    if (
      edge.downstream_kind !== trace.origin.kind ||
      edge.downstream_id !== trace.origin.id
    ) {
      continue;
    }
    const locator = (edge.locator ?? null) as Record<string, unknown> | null;
    sources.add(edge.upstream_kind, edge.upstream_id, locator, {
      identity:
        locator && typeof locator.identity === "object"
          ? identityText(locator.identity as Record<string, unknown>)
          : null,
      columns: Array.isArray(locator?.columns)
        ? (locator.columns as unknown[]).filter(
            (column): column is string => typeof column === "string",
          )
        : typeof locator?.column === "string"
          ? [locator.column]
          : locator?.cell &&
              typeof locator.cell === "object" &&
              "column" in locator.cell &&
              typeof locator.cell.column === "string"
            ? [locator.cell.column]
            : [],
      mappingId: null,
      writtenAt: edge.created_at,
      citation: null,
      transactionId:
        locator && typeof locator.transaction_id === "string"
          ? locator.transaction_id
          : null,
      fingerprint: null,
      superseded: false,
    });
  }
  return sources.list();
}

/** How many sources recorded each distinct value, most common first. */
export function valueAgreement(
  records: readonly PropertyProvenanceRecord[],
): { fingerprint: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const record of records) {
    // A superseded record (stale or archived) is an earlier value, not a
    // source disagreeing with the current one.
    if (!record.value_fingerprint || record.status !== "active") continue;
    counts.set(
      record.value_fingerprint,
      (counts.get(record.value_fingerprint) ?? 0) + 1,
    );
  }
  return [...counts.entries()]
    .map(([fingerprint, count]) => ({ fingerprint, count }))
    .sort((left, right) => right.count - left.count);
}

/** The records merged into this value's entity that contributed to it, in
 *  the order their evidence appears. */
export function contributingRecordIds(
  records: readonly PropertyProvenanceRecord[],
): string[] {
  const ids = new Set<string>();
  for (const record of records) {
    if (record.output.entity_id) ids.add(record.output.entity_id);
  }
  return [...ids];
}

/** Sources of one asset: a table's rows, a document's passages. */
export interface SourceAssetGroup {
  key: string;
  kind: string;
  id: string;
  name: string | null;
  sources: ValueSource[];
}

/** Sources grouped by the asset they come from, in the order each asset
 *  first appears. */
export function groupSourcesByAsset(sources: readonly ValueSource[]): SourceAssetGroup[] {
  const groups = new Map<string, SourceAssetGroup>();
  for (const source of sources) {
    const key = `${source.kind}:${source.id}`;
    const group = groups.get(key) ?? { key, kind: source.kind, id: source.id, name: source.name, sources: [] };
    group.sources.push(source);
    groups.set(key, group);
  }
  return [...groups.values()];
}

/** Sources that recorded one value. */
export interface SourceValueGroup {
  key: string;
  sources: ValueSource[];
}

/**
 * Current sources grouped by the value they recorded, the most agreed-on
 * first, then the sources whose value has since been replaced. Sources
 * without a recorded value fingerprint each stand alone.
 */
export function groupSourcesByValue(sources: readonly ValueSource[]): {
  agreeing: SourceValueGroup[];
  superseded: ValueSource[];
} {
  const groups = new Map<string, SourceValueGroup>();
  const superseded: ValueSource[] = [];
  for (const source of sources) {
    if (source.superseded) {
      superseded.push(source);
      continue;
    }
    const key = source.fingerprint ?? `source:${source.key}`;
    const group = groups.get(key) ?? { key, sources: [] };
    group.sources.push(source);
    groups.set(key, group);
  }
  const agreeing = [...groups.values()].sort((left, right) => right.sources.length - left.sources.length);
  return { agreeing, superseded };
}
