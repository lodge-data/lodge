import { IconShare } from "@tabler/icons-react";
import { lazy, Suspense, useState } from "react";
import { Button } from "@/components/ui/button";
import type { AssetKind } from "@/modules/workspace/api";
import { useI18n } from "@/lib/i18n";

const LazyAssetShareDialog = lazy(() =>
  import("@/modules/members/AssetShareDialog").then((module) => ({
    default: module.AssetShareDialog,
  })),
);

interface AssetShareButtonProps {
  kind: AssetKind;
  assetId: string | undefined;
  iconOnly?: boolean;
}

/** Opens the per-asset share dialog. Hidden until the asset id is known
 * (mounted pages can pass the id as they get it from the route). */
export function AssetShareButton({
  kind,
  assetId,
  iconOnly = false,
}: AssetShareButtonProps) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  if (!assetId) return null;
  return (
    <>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setOpen(true)}
        aria-label={i18nT("Share")}
        title={i18nT("Share")}
      >
        <IconShare size={14} className={iconOnly ? "" : "mr-1"} />
        {iconOnly ? (
          <span className="sr-only">{i18nT("Share")}</span>
        ) : (
          i18nT("Share")
        )}
      </Button>
      {open ? (
        <Suspense fallback={null}>
          <LazyAssetShareDialog
            open={open}
            onClose={() => setOpen(false)}
            kind={kind}
            assetId={assetId}
          />
        </Suspense>
      ) : null}
    </>
  );
}

(AssetShareButton as { displayName?: string }).displayName = "AssetShareButton";
