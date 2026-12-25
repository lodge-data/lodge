import type { AssetKind } from "@/modules/workspace/api";

/**
 * URL-query allowlist for the artifacts-gallery filter pills.
 *
 * The gallery's pills render from a server-emitted ``facets[]`` payload driven
 * by ``WorkspaceModule.is_project_scoped``. The frontend keeps this separate
 * allowlist that gates which ``?kind=`` values survive URL parsing.
 */
export const ASSET_KINDS_ALLOWLIST: readonly AssetKind[] = [
  "entity",
  "datatable",
  "document",
  "file",
  "video",
  "video_workspace",
  "document_workspace",
  "network_workspace",
  "published_dataset",
  "transform",
  "workflow_automation",
  "spreadsheet_workspace",
  "app_workspace",
  "model",
];
