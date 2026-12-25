import type { AssetKind } from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { sourceText } from "@/lib/i18n";

export const ADMIN_ASSET_KIND_OPTIONS: AssetKind[] = [
  "entity",
  "datatable",
  "document",
  "document_workspace",
  "network_mapping",
  "network_workspace",
  "published_dataset",
  "transform",
  "model",
];

export function assetKindLabel(kind: string): string {
  return sourceText(getAssetKindMeta(kind).displayName);
}
