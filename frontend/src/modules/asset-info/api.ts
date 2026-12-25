import { apiFetch } from "@/api/client";
import type { AssetKind } from "@/modules/workspace/api";

export interface AssetRenameResponse {
  kind: AssetKind;
  id: string;
  name: string;
  old_name: string;
  renamed: boolean;
}

export async function renameAsset(
  kind: AssetKind,
  assetId: string,
  name: string,
): Promise<AssetRenameResponse> {
  return apiFetch<AssetRenameResponse>(`/assets/${kind}/${assetId}/name`, {
    method: "PATCH",
    body: JSON.stringify({ name }),
  });
}
