import type { AssetKind } from "@/modules/workspace/api";

export const ASSET_PICKER_PAGE_SIZE = 10;

export function buildAssetPickerSearchPath(opts: {
  query: string;
  size?: number;
  kindFilter?: AssetKind;
  projectIdFilter?: string;
}): string {
  const params = new URLSearchParams();
  params.set("q", opts.query.trim());
  params.set("size", String(opts.size ?? ASSET_PICKER_PAGE_SIZE));
  if (opts.kindFilter) params.append("kind", opts.kindFilter);
  if (opts.projectIdFilter) params.append("project_id", opts.projectIdFilter);
  return `/search/assets?${params.toString()}`;
}
