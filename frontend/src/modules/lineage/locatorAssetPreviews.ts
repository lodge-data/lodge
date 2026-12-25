import { apiFetch } from "@/api/client";
import type {
  GraphResponse,
  MappingConfig,
  MappingGraphResponse,
} from "@/modules/network-analysis/types";
import type { PublishedDataset } from "@/modules/publishing/api";
import type { LocatorEmbedState } from "./locatorEmbedTypes";
import {
  entityGraphPreview,
  graphPreviewFromPublicationPayload,
  mappingGraphPreview,
} from "./locatorGraphPreviews";
import { compactRows } from "./locatorValueFormatting";
import { defineSourceText, defineText } from "@/lib/i18n";

interface ConnectorPreview {
  connector_type: string;
  display_name: string;
  status: string;
  last_sync_at: string | null;
  consecutive_failures: number;
  last_error_kind: string | null;
  last_sync_summary: Record<string, unknown> | null;
}

interface NetworkWorkspacePreview {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  source_type: "entities" | "mapping";
  mapping_id: string | null;
  settings_json: Record<string, unknown>;
}

export async function loadNetworkMappingAssetPreview(
  assetId: string,
  locator: Record<string, unknown> | null,
): Promise<LocatorEmbedState> {
  const [mapping, graph] = await Promise.all([
    apiFetch<MappingConfig>(`/network/mappings/${assetId}`),
    apiFetch<MappingGraphResponse>(`/network/mappings/${assetId}/graph`),
  ]);
  return {
    status: "ready",
    title: mapping.display_name,
    network: mappingGraphPreview(graph, locator),
  };
}

export async function loadNetworkWorkspaceAssetPreview(
  assetId: string,
  locator: Record<string, unknown> | null,
): Promise<LocatorEmbedState> {
  const workspace = await apiFetch<NetworkWorkspacePreview>(
    `/network/workspaces/${assetId}`,
  );
  if (workspace.source_type === "mapping" && workspace.mapping_id) {
    const graph = await apiFetch<MappingGraphResponse>(
      `/network/mappings/${workspace.mapping_id}/graph`,
    );
    return {
      status: "ready",
      title: workspace.name,
      network: mappingGraphPreview(graph, locator),
    };
  }
  const params = new URLSearchParams({
    project_id: workspace.project_id,
    max_nodes: "80",
    max_edges: "240",
  });
  const graph = await apiFetch<GraphResponse>(`/network/graph?${params}`);
  return {
    status: "ready",
    title: workspace.name,
    network: entityGraphPreview(graph, locator),
  };
}

export async function loadConnectorAssetPreview(
  assetId: string,
): Promise<LocatorEmbedState> {
  const connector = await apiFetch<ConnectorPreview>(`/connectors/${assetId}`);
  return {
    status: "ready",
    title: connector.display_name || connector.connector_type,
    message: defineText(
      "Connector source. Open the source asset to inspect the ingestion record.",
    ),
  };
}

export async function loadPublishedDatasetAssetPreview(
  assetId: string,
  locator: Record<string, unknown> | null,
): Promise<LocatorEmbedState> {
  const publication = await apiFetch<
    PublishedDataset & {
      payload?: unknown;
      pinned_version?: { label: string | null; version_number: number } | null;
    }
  >(`/publications/${assetId}`);
  const embeddedGraph = graphPreviewFromPublicationPayload(
    publication.payload,
    locator,
  );
  if (embeddedGraph) {
    return {
      status: "ready",
      title: publication.label,
      network: embeddedGraph,
    };
  }
  return {
    status: "ready",
    title: publication.label,
    rows: compactRows([
      ["label", defineSourceText("Label"), publication.label],
      ["source", defineSourceText("Source"), publication.source_name_at_publish],
      ["source_type", defineSourceText("Source type"), publication.source_type],
      ["visibility", defineSourceText("Visibility"), publication.visibility],
      ["description", defineSourceText("Description"), publication.description ?? ""],
      [
        "pinned",
        defineSourceText("Pinned version"),
        publication.pinned_version
          ? `${publication.pinned_version.label ?? "Version"} #${
              publication.pinned_version.version_number
            }`
          : "",
      ],
    ]),
  };
}
