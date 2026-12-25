import { renameAsset } from "@/modules/asset-info/api";
import type { AssetKind } from "@/modules/workspace/api";

import type { WorkspaceKind } from "./api";
import { defineSourceText } from "@/lib/i18n";

const WORKSPACE_KIND_TO_ASSET_KIND: Record<WorkspaceKind, AssetKind | null> = {
  network: "network_workspace",
  document_workspace: "document_workspace",
  transform: "transform",
  spreadsheet: "spreadsheet_workspace",
  publication: null,
  workflow_automation: "workflow_automation",
  ontology: "ontology_workspace",
  app: "app_workspace",
  model: "model",
  video: "video_workspace",
};

export const renameWorkspaceAsset =
  (kind: WorkspaceKind) => async (id: string, name: string) => {
    const assetKind = WORKSPACE_KIND_TO_ASSET_KIND[kind];
    if (!assetKind) {
      throw new Error(
        defineSourceText("{value0} workspaces cannot be renamed", {
          value0: kind,
        }),
      );
    }
    await renameAsset(assetKind, id, name);
  };
