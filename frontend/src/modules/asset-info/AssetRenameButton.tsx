import { IconEdit } from "@tabler/icons-react";
import { lazy, Suspense, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import type { AssetKind } from "@/modules/workspace/api";
import { defineSourceText, useI18n } from "@/lib/i18n";

const LazyAssetRenameDialog = lazy(() =>
  import("./AssetRenameDialog").then((module) => ({
    default: module.AssetRenameDialog,
  })),
);

interface AssetRenameButtonProps {
  kind: AssetKind;
  assetId: string | undefined;
  currentName: string;
  onRenamed?: (name: string) => void | Promise<void>;
  iconOnly?: boolean;
}

export function AssetRenameButton({
  kind,
  assetId,
  currentName,
  onRenamed,
  iconOnly = false,
}: AssetRenameButtonProps) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const button = (
    <Button
      type="button"
      variant="outline"
      size={iconOnly ? "icon-sm" : "sm"}
      onClick={() => setOpen(true)}
      disabled={!assetId}
      data-testid="asset-rename-button"
      aria-label={i18nT("Rename")}
      title={i18nT("Rename")}
    >
      <IconEdit className="h-3.5 w-3.5" />
      {iconOnly ? (
        <span className="sr-only">{i18nT("Rename")}</span>
      ) : (
        i18nT("Rename")
      )}
    </Button>
  );

  return (
    <>
      {iconOnly ? (
        <LightweightTooltip label={defineSourceText("Rename")}>{button}</LightweightTooltip>
      ) : (
        button
      )}
      <Dialog open={open} onOpenChange={setOpen}>
        {open && assetId ? (
          <Suspense fallback={null}>
            <LazyAssetRenameDialog
              kind={kind}
              assetId={assetId}
              currentName={currentName}
              onRenamed={onRenamed}
              onClose={() => setOpen(false)}
            />
          </Suspense>
        ) : null}
      </Dialog>
    </>
  );
}

(AssetRenameButton as { displayName?: string }).displayName =
  "AssetRenameButton";
