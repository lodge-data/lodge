import { useEffect, useState } from "react";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { fetchAssetLineage, type LineageNode } from "@/modules/lineage/api";
import {
  ENTITY_PREVIEW_RELATIONSHIP_LIMIT,
  ontologyEntityDetailPath,
} from "@/modules/network-analysis/entityDetailPaths";
import type { EntityDetail } from "@/modules/network-analysis/types";
import {
  relationshipTotal,
  sourcedClaimGroups,
} from "@/modules/network-analysis/entityDetailCounts";
import type { AssetDescriptor } from "./api";
import { getAssetKindMeta } from "./assetKindMeta";
import {
  defineSourceText,
  defineText,
  sourceText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export interface MiniAssetDetail {
  summary: string | null;
  summaryLoading: boolean;
  summaryError: string | null;
  requiresDetail: boolean;
  primaryMetric: { label: LocalizedText; value: string } | null;
  secondaryMetric: { label: LocalizedText; value: string } | null;
  sourceSummary: string | null;
  provenanceSummary: string | null;
}

export type SourceLineageState =
  | { status: "loading" }
  | { status: "ready"; upstream: LineageNode[] }
  | { status: "error"; message: LocalizedText };

interface DataTableMiniRead {
  display_name: string;
  columns: { name: string; type?: string | null }[];
  column_count?: number | null;
  row_count: number | null;
  source_filename?: string | null;
  status: string;
}

interface DocumentMiniRead {
  title: LocalizedText;
  source_path: string;
  mime_type: string;
  chunk_count: number;
  processing_status: string;
  has_original_blob: boolean;
}

export function useMiniAssetDetail(asset: AssetDescriptor): MiniAssetDetail {
  const { t: i18nT } = useI18n();
  const requiresDetail =
    asset.kind === "entity" ||
    asset.kind === "datatable" ||
    asset.kind === "document";
  const entityState = useAssetFetch<EntityDetail>(
    asset.kind === "entity"
      ? ontologyEntityDetailPath(asset.id, {
          relationshipLimit: ENTITY_PREVIEW_RELATIONSHIP_LIMIT,
          facetLimit: 1,
        })
      : null,
  );
  const tableState = useAssetFetch<DataTableMiniRead>(
    asset.kind === "datatable"
      ? `/tables/${asset.id}?columns_limit=4&include_maintenance=false`
      : null,
  );
  const documentState = useAssetFetch<DocumentMiniRead>(
    asset.kind === "document" ? `/documents/${asset.id}` : null,
  );

  if (asset.kind === "entity" && entityState.status === "ready") {
    const entity = entityState.data;
    const summary =
      entity.profile?.summary ||
      entity.context_summary ||
      defineSourceText("No profile summary has been recorded yet.");
    const claimCount = sourcedClaimGroups(entity).length;
    const relationshipCount = relationshipTotal(entity);
    const relationshipSuffix =
      entity.relationships_window?.total == null &&
      entity.relationships_window?.has_more
        ? "+"
        : "";
    const evidenceCount =
      entity.profile?.provenance_summary?.evidence_count ?? null;
    const conflictCount =
      entity.profile?.provenance_summary?.conflict_count ?? null;
    return {
      summary,
      summaryLoading: false,
      summaryError: null,
      requiresDetail,
      primaryMetric: {
        label: defineText("Evidence"),
        value:
          evidenceCount !== null
            ? i18nT(
                "{count, plural, one {# evidence item} other {# evidence items}}",
                { count: evidenceCount },
              )
            : i18nT(
                "{count, plural, one {# sourced claim} other {# sourced claims}}",
                { count: claimCount },
              ),
      },
      secondaryMetric: {
        label: defineText("Relationships"),
        value: i18nT(
          "{count, plural, one {{display} linked relationship} other {{display} linked relationships}}",
          {
            count: relationshipSuffix
              ? relationshipCount + 1
              : relationshipCount,
            display: `${relationshipCount.toLocaleString(getActiveLocale())}${relationshipSuffix}`,
          },
        ),
      },
      sourceSummary: sourceSentence(asset),
      provenanceSummary:
        conflictCount !== null && conflictCount > 0
          ? i18nT(
              "{count, plural, one {# conflicting claim needs review.} other {# conflicting claims need review.}}",
              { count: conflictCount },
            )
          : evidenceCount !== null
            ? "Profile values have recorded evidence."
            : null,
    };
  }

  if (asset.kind === "datatable" && tableState.status === "ready") {
    const table = tableState.data;
    const columns = table.columns.map((column) => column.name);
    const columnCount = table.column_count ?? table.columns.length;
    return {
      summary:
        table.row_count === null
          ? columns.length > 0
            ? i18nT("Data table. Key fields include {fields}.", {
                fields: columns.join(", "),
              })
            : i18nT("Data table")
          : columns.length > 0
            ? i18nT(
                "{count, plural, one {Data table with # row. Key fields include {fields}.} other {Data table with # rows. Key fields include {fields}.}}",
                { count: table.row_count, fields: columns.join(", ") },
              )
            : i18nT(
                "{count, plural, one {Data table with # row.} other {Data table with # rows.}}",
                { count: table.row_count },
              ),
      summaryLoading: false,
      summaryError: null,
      requiresDetail,
      primaryMetric: {
        label: defineText("Rows"),
        value:
          table.row_count === null
            ? i18nT("Not counted")
            : table.row_count.toLocaleString(getActiveLocale()),
      },
      secondaryMetric: {
        label: defineText("Columns"),
        value: columnCount.toLocaleString(getActiveLocale()),
      },
      sourceSummary: table.source_filename
        ? `Created from ${humanizeSource(table.source_filename)}.`
        : sourceSentence(asset),
      provenanceSummary:
        table.status && table.status !== "ready"
          ? `Processing status is ${table.status}.`
          : null,
    };
  }

  if (asset.kind === "document" && documentState.status === "ready") {
    const document = documentState.data;
    return {
      summary: i18nT(
        "{count, plural, one {{title} is a {mimeType} with # indexed chunk.} other {{title} is a {mimeType} with # indexed chunks.}}",
        {
          title: i18nT(document.title),
          mimeType: document.mime_type || i18nT("document"),
          count: document.chunk_count,
        },
      ),
      summaryLoading: false,
      summaryError: null,
      requiresDetail,
      primaryMetric: {
        label: defineText("Chunks"),
        value: document.chunk_count.toLocaleString(getActiveLocale()),
      },
      secondaryMetric: {
        label: defineText("Original"),
        value: document.has_original_blob ? "Stored" : "Not stored",
      },
      sourceSummary: `Created from ${humanizeSource(document.source_path)}.`,
      provenanceSummary:
        document.processing_status && document.processing_status !== "ready"
          ? `Processing status is ${document.processing_status}.`
          : null,
    };
  }

  const summaryError =
    asset.kind === "entity" && entityState.status === "error"
      ? detailLoadMessage(entityState.message, i18nT)
      : asset.kind === "datatable" && tableState.status === "error"
        ? detailLoadMessage(tableState.message, i18nT)
        : asset.kind === "document" && documentState.status === "error"
          ? detailLoadMessage(documentState.message, i18nT)
          : null;

  return {
    summary: null,
    summaryLoading:
      (asset.kind === "entity" && entityState.status === "loading") ||
      (asset.kind === "datatable" && tableState.status === "loading") ||
      (asset.kind === "document" && documentState.status === "loading"),
    summaryError,
    requiresDetail,
    primaryMetric: null,
    secondaryMetric: null,
    sourceSummary: null,
    provenanceSummary: null,
  };
}

export function useAssetSourceLineage(
  asset: AssetDescriptor,
): SourceLineageState {
  const [state, setState] = useState<SourceLineageState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) setState({ status: "loading" });
    });
    fetchAssetLineage(asset.kind, asset.id, {
      direction: "upstream",
      depth: 1,
      maxNodes: 8,
      maxEdges: 12,
      maxMs: 1000,
    })
      .then((lineage) => {
        if (cancelled) return;
        setState({
          status: "ready",
          upstream: lineage.nodes.filter(
            (node) => !(node.kind === asset.kind && node.id === asset.id),
          ),
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setState({
          status: "error",
          message:
            err instanceof Error
              ? err.message
              : defineText("Failed to load lineage"),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [asset.id, asset.kind]);

  return state;
}

export function sourceLineageCopy(
  state: SourceLineageState,
  fallback: string | null,
): LocalizedText {
  if (state.status === "loading")
    return defineText("Loading source lineage...");
  if (state.status === "error") {
    return sourceText(state.message).toLowerCase().includes("session expired")
      ? defineText("Sign in to load lineage.")
      : defineText("Could not load source lineage.");
  }
  if (state.upstream.length === 0) {
    return (
      fallback ?? defineSourceText("No upstream asset is recorded in lineage.")
    );
  }

  const names = state.upstream
    .slice()
    .sort((a, b) => a.depth - b.depth)
    .slice(0, 3)
    .map(lineageNodeLabel);
  const extra = state.upstream.length - names.length;
  return defineSourceText("Fed by {value0}{value1}.", {
    value0: names.join(", "),
    value1:
      extra > 0
        ? defineSourceText(" and {count} more", {
            count: extra.toLocaleString(getActiveLocale()),
          })
        : "",
  });
}

export function metricLabel(kind: AssetDescriptor["kind"]): string {
  switch (kind) {
    case "entity":
      return defineSourceText("Evidence");
    case "datatable":
    case "spreadsheet_workspace":
      return defineSourceText("Rows");
    case "document":
    case "document_workspace":
      return defineSourceText("Content");
    default:
      return defineSourceText("Size");
  }
}

export function assetSummary(
  asset: AssetDescriptor,
  displayName: string,
  sizeText: string | null,
): string {
  const source = sourceRefLabel(asset.source_ref).toLowerCase();
  const sourcePhrase =
    source === "lineage"
      ? "Source details are recorded in lineage"
      : `Created from ${source}`;
  const columns = asset.thumbnail?.columns ?? [];
  if (asset.kind === "datatable" || asset.kind === "spreadsheet_workspace") {
    const schema =
      columns.length > 0
        ? ` Schema preview includes ${columns.slice(0, 4).join(", ")}.`
        : "";
    return `${displayName}${sizeText ? ` with ${sizeText}` : ""}. ${sourcePhrase}.${schema}`;
  }
  if (asset.kind === "entity") {
    return `${displayName}${sizeText ? ` with ${sizeText}` : ""}. ${sourcePhrase}.`;
  }
  if (asset.thumbnail?.preview_text) {
    return asset.thumbnail.preview_text;
  }
  return `${displayName}. ${sourcePhrase}.`;
}

function sourceSentence(asset: AssetDescriptor): string {
  if (!asset.source_ref) return "Source details are recorded in lineage.";
  return `Created from ${sourceRefLabel(asset.source_ref)}.`;
}

function sourceRefLabel(sourceRef: string | null): string {
  if (!sourceRef) return defineSourceText("lineage");
  if (containsUuid(sourceRef)) return defineSourceText("Linked source asset");
  return sourceRef;
}

function lineageNodeLabel(node: LineageNode): string {
  if (node.name) return node.name;
  return sourceText(getAssetKindMeta(node.kind).displayName);
}

function humanizeSource(value: string): string {
  if (!value || containsUuid(value)) return "a linked source asset";
  if (value.includes(":threads:")) return "a Gmail thread";
  return value;
}

function detailLoadMessage(
  message: LocalizedText,
  translate: ReturnType<typeof useI18n>["t"],
): string {
  if (sourceText(message).toLowerCase().includes("session expired")) {
    return translate("Sign in to load details.");
  }
  return translate("Could not load the saved summary.");
}

function containsUuid(value: string): boolean {
  return /\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b/i.test(
    value,
  );
}
