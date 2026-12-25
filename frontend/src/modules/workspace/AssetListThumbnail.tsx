import { createElement } from "react";
import { cn } from "@/lib/utils";
import { entityTypeMarkIcon } from "@/modules/admin/entityTypes/entityTypeMarkIcon";
import type { AssetDescriptor } from "./api";
import { AssetAvatar } from "./AssetAvatar";
import { getAssetKindMeta } from "./assetKindMeta";

interface AssetListThumbnailProps {
  asset: AssetDescriptor;
  className?: string;
}

export function AssetListThumbnail({
  asset,
  className,
}: AssetListThumbnailProps) {
  const meta = getAssetKindMeta(asset.kind);
  return (
    <div
      className={cn(
        "relative flex h-11 w-11 shrink-0 items-center justify-center overflow-visible rounded-md text-muted-foreground",
        className,
      )}
      data-testid="asset-thumbnail"
      data-kind={asset.kind}
    >
      {asset.avatar_url ? (
        <AssetAvatar
          avatarUrl={asset.avatar_url}
          Icon={meta.Icon}
          size={28}
          alt={asset.name}
        />
      ) : asset.kind === "entity" ? (
        createElement(
          entityTypeMarkIcon(asset.entity_type_icon, asset.entity_type_color),
          { className: "h-7 w-7" },
        )
      ) : (
        createElement(meta.Icon, {
          className: "h-7 w-7",
          "aria-hidden": true,
        })
      )}
    </div>
  );
}
