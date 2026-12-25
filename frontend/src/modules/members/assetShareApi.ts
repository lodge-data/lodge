import { apiFetch } from "@/api/client";
import type { AssetKind } from "@/modules/workspace/api";

export type AssetPermissionRole = "viewer" | "editor" | "admin";

export interface AssetPermission {
  id: string;
  user_id: string;
  email: string | null;
  display_name: string | null;
  role: AssetPermissionRole;
  added_by: string | null;
  added_at: string;
}

export interface AssetPermissionList {
  permissions: AssetPermission[];
  roles: AssetPermissionRole[];
}

export async function listAssetPermissions(
  kind: AssetKind,
  assetId: string,
): Promise<AssetPermissionList> {
  return apiFetch<AssetPermissionList>(
    `/assets/${kind}/${assetId}/permissions`,
  );
}

export async function upsertAssetPermission(
  kind: AssetKind,
  assetId: string,
  userId: string,
  role: AssetPermissionRole,
): Promise<AssetPermission> {
  return apiFetch<AssetPermission>(`/assets/${kind}/${assetId}/permissions`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId, role }),
  });
}

export async function deleteAssetPermission(
  kind: AssetKind,
  assetId: string,
  userId: string,
): Promise<void> {
  await apiFetch<void>(`/assets/${kind}/${assetId}/permissions/${userId}`, {
    method: "DELETE",
  });
}
