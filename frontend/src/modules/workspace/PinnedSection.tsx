import { IconPin, IconPinnedOff } from "@tabler/icons-react";

import { cn } from "@/lib/utils";

import { AssetThumbnail } from "./AssetThumbnail";
import type { AssetDescriptor } from "./api";
import { getAssetKindMeta } from "./assetKindMeta";
import { useI18n } from "@/lib/i18n";

interface PinnedSectionProps {
  pinned: AssetDescriptor[];
  onOpen?: (asset: AssetDescriptor) => void;
  onUnpin?: (asset: AssetDescriptor) => void | Promise<void>;
  onMove?: (
    asset: AssetDescriptor,
    direction: "up" | "down",
  ) => void | Promise<void>;
}

/** Sticky pinned section that renders above the artifact list,
 * regardless of the active group-by. Reads the materialized
 * descriptors from ``GET /pins/descriptors`` so pinned assets show
 * the same name + kind + thumbnail as the main list, in pin
 * sort_order. Empty when nothing is pinned — the row simply
 * doesn't render. */
export function PinnedSection({
  pinned,
  onOpen,
  onUnpin,
  onMove,
}: PinnedSectionProps) {
  const { t: i18nT } = useI18n();
  if (pinned.length === 0) return null;
  return (
    <div
      className="bg-muted/30 border-border border-b"
      data-testid="workspace-pinned-section"
    >
      <div className="text-muted-foreground flex items-center gap-1.5 px-3 py-1.5 text-caption font-semibold uppercase tracking-wide">
        <IconPin className="h-3 w-3" />
        {i18nT("Pinned")}
        <span className="text-muted-foreground/80 ml-1 text-caption font-medium normal-case tracking-normal">
          {pinned.length}
        </span>
      </div>
      <ul className="flex flex-wrap gap-2 px-3 pb-2">
        {pinned.map((asset, index) => {
          const meta = getAssetKindMeta(asset.kind);
          return (
            <li
              key={`${asset.kind}:${asset.id}`}
              className={cn(
                "group bg-background hover:bg-surface-hover flex max-w-[260px] items-center gap-2 rounded-md border px-2 py-1 text-xs transition-colors",
                asset.archived_at && "opacity-60",
              )}
              data-testid="workspace-pinned-item"
              data-asset-kind={asset.kind}
              data-asset-id={asset.id}
            >
              <button
                type="button"
                onClick={() => onOpen?.(asset)}
                className="flex flex-1 items-center gap-2 truncate text-left"
              >
                <AssetThumbnail asset={asset} size="sm" />
                <span className="flex min-w-0 flex-col">
                  <span className="truncate font-medium">{asset.name}</span>
                  <span className="text-muted-foreground/80 text-caption uppercase tracking-wide">
                    {i18nT(meta.displayName)}
                  </span>
                </span>
              </button>
              {onMove && (
                <div className="flex flex-col gap-px opacity-0 transition group-hover:opacity-100">
                  <button
                    type="button"
                    aria-label={i18nT("Move pin up")}
                    className="text-muted-foreground hover:text-foreground text-caption leading-none"
                    onClick={() => void onMove(asset, "up")}
                    disabled={index === 0}
                  >
                    ▲
                  </button>
                  <button
                    type="button"
                    aria-label={i18nT("Move pin down")}
                    className="text-muted-foreground hover:text-foreground text-caption leading-none"
                    onClick={() => void onMove(asset, "down")}
                    disabled={index === pinned.length - 1}
                  >
                    ▼
                  </button>
                </div>
              )}
              {onUnpin && (
                <button
                  type="button"
                  aria-label={i18nT("Unpin")}
                  className="text-muted-foreground hover:text-destructive opacity-0 transition group-hover:opacity-100"
                  onClick={() => void onUnpin(asset)}
                  data-testid="workspace-pinned-unpin"
                >
                  <IconPinnedOff className="h-3.5 w-3.5" />
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
