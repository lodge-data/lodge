import { browserReadUrl } from "@/api/browserUrls";
import { apiFetch } from "@/api/client";

import type { AssetKind } from "./api";

export interface AssetAvatarRead {
  asset_kind: string;
  asset_id: string;
  url: string;
  content_type: string;
  size_bytes: number;
  source: "upload" | "agent" | "property";
  source_ref: string | null;
  updated_at: string;
}

/** Serve/mutate path for an asset's avatar. Exported so the surfaces that hold
 *  only an id derive the URL from one place rather than three. */
export function avatarPath(assetKind: AssetKind, assetId: string): string {
  return `/assets/${encodeURIComponent(assetKind)}/${encodeURIComponent(assetId)}/avatar`;
}

/** Upload an image for an asset. */
export async function uploadAssetAvatar(
  assetKind: AssetKind,
  assetId: string,
  file: File,
): Promise<AssetAvatarRead> {
  const body = new FormData();
  body.append("file", file);
  return apiFetch<AssetAvatarRead>(avatarPath(assetKind, assetId), {
    method: "POST",
    body,
  });
}

/** Remove an asset's picture so it falls back to its kind mark. */
export async function removeAssetAvatar(
  assetKind: AssetKind,
  assetId: string,
): Promise<void> {
  await apiFetch<void>(avatarPath(assetKind, assetId), { method: "DELETE" });
}

/** Absolute serve URL, for surfaces that render the image directly. */
export function avatarUrlFor(assetKind: AssetKind, assetId: string): string {
  return browserReadUrl(avatarPath(assetKind, assetId));
}
