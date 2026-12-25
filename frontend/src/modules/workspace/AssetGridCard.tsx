import { IconPencil, IconShare, IconShieldCheck } from "@tabler/icons-react";
import { toast } from "sonner";
import {
  ShellAlertTriangleIcon,
  ShellArchiveIcon,
  ShellArchiveOffIcon,
  ShellDotsVerticalIcon,
  ShellTrashIcon,
} from "@/components/layout/ShellIcons";
import { Button } from "@/components/ui/button";
import { isPublishableWorkspaceKind } from "@/modules/publishing/api";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import { type AssetDescriptor } from "./api";
import { selectionCheckboxProps } from "./selectionOps";
import { getAssetKindMeta } from "./assetKindMeta";
import { AssetThumbnail } from "./AssetThumbnail";
import { formatRelative, formatSize } from "./format";
import { LiveAssetButton } from "./LiveAssetButton";
import { TagChip } from "./TagChip";
import { preloadAssetInfoRoute } from "./assetInfoPreload";
import { UpstreamPendingBadge } from "./UpstreamPendingBadge";
import { useI18n } from "@/lib/i18n";

interface AssetGridCardProps {
  asset: AssetDescriptor;
  onClick?: (asset: AssetDescriptor) => void;
  onRename?: (asset: AssetDescriptor) => void;
  onDelete?: (asset: AssetDescriptor) => void;
  onPublish?: (asset: AssetDescriptor) => void;
  onArchive?: (asset: AssetDescriptor) => Promise<void> | void;
  onRestore?: (asset: AssetDescriptor) => Promise<void> | void;
  onToggleLive?: (asset: AssetDescriptor) => Promise<void> | void;
  selected?: boolean;
  /** ``shiftKey`` is set when the user held Shift; the parent uses it
   * to expand a range from the last anchor. */
  onToggleSelect?: (asset: AssetDescriptor, shiftKey?: boolean) => void;
  anySelected?: boolean;
  focused?: boolean;
  /** Highlights the card whose details are shown in the workspace sidebar. */
  active?: boolean;
}

/** Card variant of the row: large thumbnail header + name/badge + meta
 * footer + tag strip. Sized to fit ~3-5 across at typical viewport
 * widths via the grid container. */
export function AssetGridCard({
  asset,
  onClick,
  onRename,
  onDelete,
  onPublish,
  onArchive,
  onRestore,
  onToggleLive,
  selected,
  onToggleSelect,
  anySelected,
  focused,
  active,
}: AssetGridCardProps) {
  const { t: i18nT } = useI18n();
  const meta = getAssetKindMeta(asset.kind);
  const kindLabel =
    asset.kind === "entity" && asset.entity_type
      ? `${i18nT(meta.displayName)} · ${asset.entity_type}`
      : meta.displayName;
  const chatKind = meta.chatKind;
  const canRename =
    onRename !== undefined && chatKind !== null && chatKind !== "publication";
  const canDelete = onDelete !== undefined && chatKind !== null;
  const isPublication = chatKind === "publication";
  const canPublish =
    onPublish !== undefined && isPublishableWorkspaceKind(chatKind);

  const handleClick = () => onClick?.(asset);
  const handleOpenIntent = () => preloadAssetInfoRoute(asset);
  const handleCopyLink = () => {
    navigator.clipboard.writeText(
      `${window.location.origin}/artifacts#${asset.kind}:${asset.id}`,
    );
    toast.success(i18nT("Link copied"));
  };

  const showCheckbox = onToggleSelect !== undefined;
  const isArchived = asset.archived_at !== null;

  return (
    <div
      className={cn(
        "group border-border bg-card relative flex flex-col overflow-hidden rounded-md border transition-all",
        "hover:border-foreground/20 hover:shadow-md",
        selected && "border-selection-border bg-selection-fill",
        active && "selection-glass",
        focused && "border-selection-border-strong ring-1 ring-selection-border",
        isArchived && "opacity-60",
      )}
      data-testid={`workspace-grid-${asset.kind}`}
      data-asset-id={asset.id}
      data-selected={selected ? "true" : undefined}
      data-active={active ? "true" : undefined}
      onPointerEnter={handleOpenIntent}
    >
      {showCheckbox && (
        <input
          type="checkbox"
          checked={!!selected}
          {...selectionCheckboxProps(asset, onToggleSelect)}
          aria-label={i18nT("Select {value0}", { value0: asset.name })}
          data-testid="asset-grid-checkbox"
          className={cn(
            "text-primary border-border absolute left-2 top-2 z-10 h-4 w-4 cursor-pointer rounded transition-opacity",
            selected || anySelected
              ? "opacity-100"
              : "opacity-0 group-hover:opacity-100",
          )}
        />
      )}
      <button
        type="button"
        onClick={handleClick}
        onFocus={handleOpenIntent}
        aria-label={i18nT("Open {value0}", { value0: asset.name })}
        className="focus-visible:outline-primary/70 aspect-[4/3] w-full focus-visible:outline focus-visible:outline-2"
      >
        <AssetThumbnail asset={asset} size="lg" />
      </button>

      <div className="flex flex-1 flex-col gap-1.5 p-2.5">
        <div className="flex items-start justify-between gap-1">
          <button
            type="button"
            onClick={handleClick}
            onFocus={handleOpenIntent}
            className="focus-visible:outline-primary/70 min-w-0 flex-1 text-left focus-visible:outline focus-visible:outline-2"
          >
            <h3 className="truncate text-sm font-medium leading-tight">
              {asset.name}
            </h3>
          </button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                aria-label={i18nT("More actions")}
                className="-mr-1 -mt-1 h-6 w-6 opacity-0 transition group-hover:opacity-100 data-[state=open]:opacity-100"
                data-testid="asset-grid-menu"
              >
                <ShellDotsVerticalIcon className="h-3.5 w-3.5" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {canRename && (
                <DropdownMenuItem onSelect={() => onRename?.(asset)}>
                  <IconPencil className="h-3.5 w-3.5" />
                  {i18nT("Rename")}
                </DropdownMenuItem>
              )}
              {canPublish && (
                <DropdownMenuItem onSelect={() => onPublish?.(asset)}>
                  <IconShieldCheck className="h-3.5 w-3.5" />
                  {i18nT("Publish")}
                </DropdownMenuItem>
              )}
              <DropdownMenuItem onSelect={handleCopyLink}>
                <IconShare className="h-3.5 w-3.5" />
                {i18nT("Copy link")}
              </DropdownMenuItem>
              {isArchived
                ? onRestore && (
                    <DropdownMenuItem onSelect={() => void onRestore(asset)}>
                      <ShellArchiveOffIcon className="h-3.5 w-3.5" />
                      {i18nT("Restore")}
                    </DropdownMenuItem>
                  )
                : onArchive && (
                    <DropdownMenuItem onSelect={() => void onArchive(asset)}>
                      <ShellArchiveIcon className="h-3.5 w-3.5" />
                      {i18nT("Archive")}
                    </DropdownMenuItem>
                  )}
              {canDelete && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onSelect={() => onDelete?.(asset)}
                    className="text-destructive focus:text-destructive"
                  >
                    <ShellTrashIcon className="h-3.5 w-3.5" />
                    {isPublication ? i18nT("Unpublish") : i18nT("Delete")}
                  </DropdownMenuItem>
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>

        <div className="flex flex-wrap items-center gap-1">
          <span
            className={cn(
              "inline-flex shrink-0 items-center rounded-full border px-1.5 py-px text-caption font-medium",
              meta.badgeClass,
            )}
          >
            {i18nT(kindLabel)}
          </span>
          {isArchived && (
            <span className="bg-muted text-muted-foreground inline-flex shrink-0 items-center gap-1 rounded-full border px-1.5 py-px text-caption font-medium uppercase tracking-wide">
              <ShellArchiveIcon className="h-2.5 w-2.5" />
              {i18nT("Archived")}
            </span>
          )}
          {asset.staleness === "stale" && (
            <span
              className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/10 px-1.5 py-px text-caption font-medium uppercase tracking-wide text-amber-400"
              title={i18nT(
                "Upstream materialized more recently — contents may be stale",
              )}
            >
              <ShellAlertTriangleIcon className="h-2.5 w-2.5" aria-hidden />
              {i18nT("Stale")}
            </span>
          )}
          {asset.staleness === "upstream_pending" && (
            <UpstreamPendingBadge asset={asset} />
          )}
          <LiveAssetButton asset={asset} onToggle={onToggleLive} />
        </div>

        <div className="text-muted-foreground mt-auto flex items-center justify-between gap-2 text-caption">
          <span className="tabular-nums">
            {formatRelative(asset.updated_at)}
          </span>
          {asset.size_metric !== null && asset.size_metric !== undefined && (
            <span className="tabular-nums">
              {formatSize(
                asset.kind,
                asset.size_metric,
                asset.thumbnail?.processing_status,
              )}
            </span>
          )}
        </div>

        {asset.tags.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            {asset.tags.slice(0, 4).map((t) => (
              <TagChip key={t.label} tag={t} compact />
            ))}
            {asset.tags.length > 4 && (
              <span className="text-muted-foreground text-caption">
                +{asset.tags.length - 4}
              </span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
