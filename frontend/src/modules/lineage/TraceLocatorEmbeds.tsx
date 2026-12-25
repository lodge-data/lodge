import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { EntityDetail } from "@/modules/network-analysis/types";
import {
  ENTITY_PREVIEW_RELATIONSHIP_LIMIT,
  ontologyEntityDetailPath,
} from "@/modules/network-analysis/entityDetailPaths";
import { getSpreadsheetWorkspace } from "@/modules/spreadsheet/api";
import { spreadsheetSelectionFromLocator } from "@/modules/spreadsheet/spreadsheetLocatorSelection";
import { fetchTransform } from "@/modules/transforms/api";
import type { AssetKind } from "@/modules/workspace/api";
import { formatLocatorBreadcrumb } from "@/modules/workspace/assetLocators";
import type { TraceEdge, TraceNode } from "./api";
import {
  loadConnectorAssetPreview,
  loadNetworkMappingAssetPreview,
  loadNetworkWorkspaceAssetPreview,
  loadPublishedDatasetAssetPreview,
} from "./locatorAssetPreviews";
import type { LocatorEmbedState } from "./locatorEmbedTypes";
import { loadDataTableAssetPreview } from "./locatorTablePreview";
import {
  loadDocumentAssetPreview,
  loadDocumentWorkspaceAssetPreview,
} from "./locatorTextPreview";
import {
  displayValue,
  labelFromKey,
  summarizeValue,
} from "./locatorValueFormatting";
import { spreadsheetPreviewForLocator } from "./provenancePreviews";
import {
  ReadOnlyGridPreview,
  ReadOnlyLoadingPreview,
  ReadOnlyMessagePreview,
  ReadOnlyNetworkPreview,
  ReadOnlyRowsPreview,
  ReadOnlySpreadsheetPreview,
  ReadOnlyTextPreview,
} from "./TraceLocatorEmbedSurfaces";
import {
  defineSourceText,
  defineText,
  sourceText,
  useI18n,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

type LocatorRole = "source" | "target";

const locatorPreviewCache = new Map<string, Promise<LocatorEmbedState>>();
const LOCATOR_PREVIEW_CACHE_VERSION = "asset-preview-v4";

export function TraceLocatorEmbeds({
  edge,
  upstream,
  downstream,
}: {
  edge: TraceEdge;
  upstream: TraceNode | undefined;
  downstream: TraceNode | undefined;
}) {
  const sourceLocator = edge.locator ?? null;
  const targetLocator = edge.target_locator ?? null;
  return (
    <div className="mt-2 grid gap-2">
      <TraceLocatorEmbed
        role="source"
        kind={edge.upstream_kind}
        assetId={edge.upstream_id}
        locator={sourceLocator}
        node={upstream}
      />
      <TraceLocatorEmbed
        role="target"
        kind={edge.downstream_kind}
        assetId={edge.downstream_id}
        locator={targetLocator}
        node={downstream}
      />
    </div>
  );
}

export function TraceLocatorEmbed({
  role,
  kind,
  assetId,
  locator,
  node,
}: {
  role: LocatorRole;
  kind: AssetKind;
  assetId: string;
  locator: Record<string, unknown> | null;
  node?: TraceNode;
}) {
  const { t: i18nT } = useI18n();
  const state = useLocatorEmbedState(kind, assetId, locator, node);
  if (state.status === "idle" && !locator) return null;
  if (state.status === "idle") return null;

  if (state.status === "loading") {
    return (
      <ReadOnlyLoadingPreview
        label={role === "source" ? defineSourceText("Loading source") : defineSourceText("Loading target")}
      />
    );
  }
  if (state.status === "error") {
    return (
      <ReadOnlyMessagePreview
        message={i18nT(
          state.message ??
            "No embedded preview is available for this location.",
        )}
      />
    );
  }
  if (state.spreadsheet) {
    return (
      <ReadOnlySpreadsheetPreview
        workspaceId={state.spreadsheet.workspaceId}
        stateJson={state.spreadsheet.stateJson}
        selection={state.spreadsheet.selection}
      />
    );
  }
  if (state.network) {
    return (
      <ReadOnlyNetworkPreview
        nodes={state.network.nodes}
        edges={state.network.edges}
        selectedNodeId={state.network.selectedNodeId}
      />
    );
  }
  if (state.text) return <ReadOnlyTextPreview text={state.text} />;
  if (state.grid) {
    return (
      <ReadOnlyGridPreview
        columns={state.grid.columns}
        rows={state.grid.rows}
        highlightLabel={state.grid.highlightLabel}
      />
    );
  }
  if (state.rows?.length) return <ReadOnlyRowsPreview rows={state.rows} />;
  return (
    <ReadOnlyMessagePreview
      message={i18nT(
        state.message ?? "No embedded preview is available for this location.",
      )}
    />
  );
}

function useLocatorEmbedState(
  kind: AssetKind,
  assetId: string,
  locator: Record<string, unknown> | null,
  node: TraceNode | undefined,
): LocatorEmbedState {
  const [state, setState] = useState<LocatorEmbedState>({ status: "idle" });
  const nodeAccessible = node?.accessible;
  const nodeState = node?.state;
  useEffect(() => {
    let cancelled = false;
    if (
      nodeAccessible !== undefined &&
      (!nodeAccessible || nodeState !== "available")
    ) {
      queueMicrotask(() => {
        if (!cancelled) setState({ status: "idle" });
      });
      return () => {
        cancelled = true;
      };
    }
    const fallback = fallbackLocatorState(kind, locator);
    const cacheKey = locatorPreviewCacheKey(kind, assetId, locator);
    let cached = locatorPreviewCache.get(cacheKey);
    if (!cached) {
      cached = loadLocatorPreview(kind, assetId, locator);
      locatorPreviewCache.set(cacheKey, cached);
    }
    queueMicrotask(() => {
      if (!cancelled) setState({ ...fallback, status: "loading" });
    });
    cached
      .then((next) => {
        if (!cancelled) setState(next);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setState({
            status: "error",
            message: previewFailureMessage(kind, err),
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [assetId, kind, locator, nodeAccessible, nodeState]);
  return state;
}

function fallbackLocatorState(
  kind: AssetKind,
  locator: Record<string, unknown> | null,
): LocatorEmbedState {
  return {
    status: "ready",
    title: kind.replace(/_/g, " "),
    subtitle:
      formatLocatorBreadcrumb(kind, locator) ?? defineText("Whole asset"),
    rows: fallbackLocatorRows(kind, locator).map((row) => ({
      ...row,
      label: sourceText(row.label),
    })),
  };
}

function fallbackLocatorRows(
  kind: AssetKind,
  locator: Record<string, unknown> | null,
): { key: string; label: LocalizedText; value: string }[] {
  const location = formatLocatorBreadcrumb(kind, locator);
  if (!locator) {
    return [
      {
        key: "locator:scope",
        label: defineText("Scope"),
        value: "Whole asset",
      },
    ];
  }
  const rows: { key: string; label: LocalizedText; value: string }[] = [];
  if (location) {
    rows.push({
      key: "locator:location",
      label: defineText("Location"),
      value: location,
    });
  }
  const focusedKeys = [
    "column",
    "columns",
    "cell",
    "property",
    "properties",
    "sheet",
    "range",
    "page_number",
    "chunk_index",
    "turn_index",
    "tool_call_id",
  ];
  for (const key of focusedKeys) {
    if (Object.prototype.hasOwnProperty.call(locator, key)) {
      rows.push({
        key: `locator:${key}`,
        label: labelFromKey(key),
        value: displayValue(locator[key]),
      });
    }
  }
  if (rows.length === 0) {
    rows.push({
      key: "locator:recorded",
      label: defineText("Recorded"),
      value: location ?? "Locator recorded",
    });
  }
  return rows.slice(0, 6);
}

function locatorPreviewCacheKey(
  kind: AssetKind,
  assetId: string,
  locator: Record<string, unknown> | null,
): string {
  return `${LOCATOR_PREVIEW_CACHE_VERSION}:${kind}:${assetId}:${
    locator ? JSON.stringify(locator) : ""
  }`;
}

function previewFailureMessage(kind: AssetKind, err: unknown): string {
  if (kind === "datatable") {
    return defineSourceText("Source row is unavailable for this table snapshot.");
  }
  return err instanceof Error ? err.message : defineSourceText("Preview failed");
}

async function loadLocatorPreview(
  kind: AssetKind,
  assetId: string,
  locator: Record<string, unknown> | null,
): Promise<LocatorEmbedState> {
  if (kind === "document_workspace") {
    return loadDocumentWorkspaceAssetPreview(assetId, locator);
  }
  if (kind === "document") {
    return loadDocumentAssetPreview(assetId, locator);
  }
  if (kind === "spreadsheet_workspace") {
    const workspace = await getSpreadsheetWorkspace(assetId);
    const selection = locator
      ? spreadsheetSelectionFromLocator(
          workspace.state_json,
          "spreadsheet_workspace",
          locator,
          null,
        )
      : null;
    const fallback = spreadsheetPreviewForLocator(
      workspace.state_json,
      locator,
    );
    return {
      status: "ready",
      title: workspace.name,
      subtitle: fallback
        ? sourceText(fallback.label)
        : (formatLocatorBreadcrumb("spreadsheet_workspace", locator) ??
          defineText("Workbook")),
      spreadsheet: {
        workspaceId: workspace.id,
        stateJson: workspace.state_json,
        selection,
      },
    };
  }
  if (kind === "datatable") {
    return loadDataTableAssetPreview(assetId, locator);
  }
  if (kind === "entity") {
    const entity = await apiFetch<EntityDetail>(
      ontologyEntityDetailPath(assetId, {
        relationshipLimit: ENTITY_PREVIEW_RELATIONSHIP_LIMIT,
        facetLimit: 1,
      }),
    );
    const profile = entity.profile ?? null;
    const properties = profile?.properties ?? entity.properties ?? {};
    const propertyName =
      typeof locator?.property === "string" ? locator.property : undefined;
    if (
      propertyName &&
      Object.prototype.hasOwnProperty.call(properties, propertyName)
    ) {
      return {
        status: "ready",
        title: profile?.display_name ?? entity.canonical_name,
        rows: [
          {
            key: propertyName,
            label: propertyName,
            value: displayValue(properties[propertyName]),
          },
        ],
      };
    }
    return {
      status: "ready",
      title: profile?.display_name ?? entity.canonical_name,
      text: profile?.summary ?? entity.context_summary ?? "",
    };
  }
  if (kind === "network_mapping") {
    return loadNetworkMappingAssetPreview(assetId, locator);
  }
  if (kind === "network_workspace") {
    return loadNetworkWorkspaceAssetPreview(assetId, locator);
  }
  if (kind === "connector") {
    return loadConnectorAssetPreview(assetId);
  }
  if (kind === "published_dataset") {
    return loadPublishedDatasetAssetPreview(assetId, locator);
  }
  if (kind === "transform") {
    const transform = await fetchTransform(assetId);
    return {
      status: "ready",
      title: transform.display_name,
      subtitle: transform.operation_kind,
      text: transform.source_code || summarizeValue(transform.operation_config),
    };
  }
  return fallbackLocatorState(kind, locator);
}
