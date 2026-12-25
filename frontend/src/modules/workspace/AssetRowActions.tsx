import {
  IconArchive,
  IconArchiveOff,
  IconDotsVertical,
  IconPencil,
  IconPin,
  IconPinnedOff,
  IconShare,
  IconShieldCheck,
  IconTrash,
} from "@tabler/icons-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { isPublishableWorkspaceKind } from "@/modules/publishing/api";
import type { AssetDescriptor } from "./api";
import { getAssetKindMeta } from "./assetKindMeta";
import { useI18n } from "@/lib/i18n";

interface AssetRowActionsProps {
  asset: AssetDescriptor;
  open: boolean;
  pinned?: boolean;
  onOpenChange: (open: boolean) => void;
  onRename?: (asset: AssetDescriptor) => void;
  onDelete?: (asset: AssetDescriptor) => void;
  onPublish?: (asset: AssetDescriptor) => void;
  onArchive?: (asset: AssetDescriptor) => Promise<void> | void;
  onRestore?: (asset: AssetDescriptor) => Promise<void> | void;
  onPin?: (asset: AssetDescriptor) => Promise<void> | void;
  onUnpin?: (asset: AssetDescriptor) => Promise<void> | void;
}

export function AssetRowActions({
  asset,
  open,
  pinned,
  onOpenChange,
  onRename,
  onDelete,
  onPublish,
  onArchive,
  onRestore,
  onPin,
  onUnpin,
}: AssetRowActionsProps) {
  const { t: i18nT } = useI18n();
  const chatKind = getAssetKindMeta(asset.kind).chatKind;
  const canRename =
    onRename !== undefined && chatKind !== null && chatKind !== "publication";
  const canDelete = onDelete !== undefined && chatKind !== null;
  const isPublication = chatKind === "publication";
  const canPublish =
    onPublish !== undefined && isPublishableWorkspaceKind(chatKind);
  const isArchived = asset.archived_at !== null;

  const handleCopyLink = () => {
    navigator.clipboard.writeText(
      `${window.location.origin}/artifacts#${asset.kind}:${asset.id}`,
    );
    toast.success(i18nT("Link copied"));
  };

  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={i18nT("More actions")}
          className="text-muted-foreground hover:text-foreground h-7 w-7 opacity-0 transition group-hover:opacity-100 data-[state=open]:opacity-100"
          data-testid="asset-row-menu"
        >
          <IconDotsVertical className="h-4 w-4" />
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
        {pinned
          ? onUnpin && (
              <DropdownMenuItem
                onSelect={() => void onUnpin(asset)}
                data-testid="asset-row-unpin"
              >
                <IconPinnedOff className="h-3.5 w-3.5" />
                {i18nT("Unpin from project")}
              </DropdownMenuItem>
            )
          : onPin && (
              <DropdownMenuItem
                onSelect={() => void onPin(asset)}
                data-testid="asset-row-pin"
              >
                <IconPin className="h-3.5 w-3.5" />
                {i18nT("Pin to project")}
              </DropdownMenuItem>
            )}
        {isArchived
          ? onRestore && (
              <DropdownMenuItem
                onSelect={() => void onRestore(asset)}
                data-testid="asset-row-restore"
              >
                <IconArchiveOff className="h-3.5 w-3.5" />
                {i18nT("Restore")}
              </DropdownMenuItem>
            )
          : onArchive && (
              <DropdownMenuItem
                onSelect={() => void onArchive(asset)}
                data-testid="asset-row-archive"
              >
                <IconArchive className="h-3.5 w-3.5" />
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
              <IconTrash className="h-3.5 w-3.5" />
              {isPublication ? i18nT("Unpublish") : i18nT("Delete")}
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
