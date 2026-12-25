import type { AssetDescriptor } from "./api";

const HUB_KINDS = new Set<string>([
  "document_workspace",
  "network_workspace",
  "published_dataset",
  "transform",
  "workflow_automation",
  "spreadsheet_workspace",
  "ontology_workspace",
]);

const preloadedKinds = new Set<string>();

/** Warm the ResearchView chunk ahead of opening a workspace. */
export function preloadResearchRoute(): void {
  if (preloadedKinds.has("chat")) return;
  preloadedKinds.add("chat");
  void import("@/modules/research-agent/ResearchView").catch(() => {
    preloadedKinds.delete("chat");
  });
}

export function preloadAssetInfoRoute(asset: AssetDescriptor): void {
  if (preloadedKinds.has(asset.kind)) return;
  preloadedKinds.add(asset.kind);
  void preloadAssetInfoRouteModule(asset.kind).catch(() => {
    preloadedKinds.delete(asset.kind);
  });
}

function preloadAssetInfoRouteModule(kind: string): Promise<unknown> {
  switch (kind) {
    case "document":
      return import("@/pages/DocumentInfoPage");
    case "file":
      return import("@/pages/FileInfoPage");
    case "entity":
      return import("@/pages/EntityInfoPage");
    case "datatable":
      return import("@/pages/DataTableInfoPage");
    case "network_mapping":
      return import("@/modules/network-analysis/NetworkView");
    case "conversation":
    case "chat":
      return import("@/modules/research-agent/ResearchView");
    default:
      if (HUB_KINDS.has(kind)) return import("@/pages/WorkspaceHubPage");
      return Promise.resolve();
  }
}
