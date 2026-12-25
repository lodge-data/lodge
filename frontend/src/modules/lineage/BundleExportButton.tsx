import { defineSourceText } from "@/lib/i18n";
import { IconArchive, IconLoader2 } from "@tabler/icons-react";
import type { VariantProps } from "class-variance-authority";
import { useState } from "react";
import { Button, buttonVariants } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import type { AssetKind } from "@/modules/workspace/api";
import { downloadLineageBundle } from "./lineageBundleDownload";

interface Props {
  /** The asset whose lineage subgraph the export should bundle. The
   * backend's ``GET /api/assets/{kind}/{id}/lineage-bundle.zip``
   * endpoint walks the DAG both directions from this origin and
   * materializes every reachable asset's canonical content. ``id``
   * accepts ``undefined`` so callers don't have to guard on
   * ``useParams`` typing — the component renders nothing until the
   * id is present (matches ``CitationButton`` + ``AssetShareButton``
   * convention). */
  asset: { kind: AssetKind; id: string | undefined };
  /** Trigger button variant. Defaults to ``"outline"`` for info/hub
   * pages; workspace headers pass ``"ghost"`` to match the
   * surrounding action buttons. */
  triggerVariant?: VariantProps<typeof buttonVariants>["variant"];
  /** Trigger button size. Defaults to ``"sm"``; dense toolbars pass
   * ``"xs"`` to match the chip-sized neighbors. */
  triggerSize?: VariantProps<typeof buttonVariants>["size"];
  /** Optional custom label. Defaults to "Export". */
  label?: string;
  /** Dense workspace bars can show icon-only while preserving labels for assistive tech. */
  iconOnly?: boolean;
}

/** Download a ZIP of the asset's full lineage subgraph plus every
 * reachable asset's canonical content. Mounts on each per-surface
 * detail page using the same pattern as ``CitationButton`` so the
 * affordance lives wherever the user works.
 *
 * Uses ``fetch`` + ``Blob`` + programmatic ``<a download>`` rather
 * than a direct ``<a href download>`` link. The direct-link approach
 * triggers a full browser navigation: if anything other than
 * ``200 + Content-Disposition: attachment`` comes back (auth
 * expired → 401 JSON, backend 500, upstream timeout, dropped
 * connection), the browser lands on that response as the tab's new
 * page — surfacing as a generic "site can't be reached" page that
 * gives the user no useful information. The fetch path keeps the
 * tab on the current page, sends the same cookie credentials, reads
 * the server's suggested filename from ``Content-Disposition``, and
 * routes failures to a toast with the actual status. Mirrors the
 * download pattern used in ``AdminBillingReports`` and
 * ``CodebookMappingControls``.
 */
export function BundleExportButton({
  asset,
  triggerVariant = "outline",
  triggerSize = "sm",
  label = defineSourceText("Export"),
  iconOnly = false,
}: Props) {
  const [downloading, setDownloading] = useState(false);

  if (!asset.id) return null;
  // Snapshot both at render time so an in-flight download's URL
  // can't drift if the parent re-renders with a different asset
  // between click and the fetch's `await` resolving.
  const assetId = asset.id;
  const assetKind = asset.kind;
  // Icon size matches each surface's prevailing convention so the
  // affordance reads as a peer of the buttons it sits next to:
  // - xs (workspace headers): 12px (h-3 w-3) -- matches Publish,
  //   Sync, Versions, etc. siblings in those dense toolbars.
  // - sm (info/hub pages): 14px (h-3.5 w-3.5) -- matches "Open
  //   original", "Open editor", "Share", etc.
  // Hardcoding ``size-4`` (16px, the button variant's default) made
  // the icon visibly larger than every neighbor on info pages and
  // oversized for the 24px-tall xs button.
  const iconClass = triggerSize === "xs" ? "h-3 w-3" : "h-3.5 w-3.5";
  const effectiveSize = iconOnly
    ? triggerSize === "xs"
      ? "icon-xs"
      : "icon-sm"
    : triggerSize;

  async function handleDownload() {
    setDownloading(true);
    try {
      await downloadLineageBundle({ kind: assetKind, id: assetId });
    } finally {
      setDownloading(false);
    }
  }

  const tooltip =
    defineSourceText("Download a ZIP of this asset and every reachable lineage neighbor");
  const button = (
    <Button
      variant={triggerVariant}
      size={effectiveSize}
      data-testid="bundle-export-button"
      disabled={downloading}
      aria-label={label}
      onClick={() => {
        void handleDownload();
      }}
      title={tooltip}
    >
      {downloading ? (
        <IconLoader2 className={`${iconClass} animate-spin`} />
      ) : (
        <IconArchive className={iconClass} />
      )}
      {!iconOnly && label}
    </Button>
  );

  if (!iconOnly) return button;

  return (
    <LightweightTooltip label={label}>
      {downloading ? <span className="inline-flex">{button}</span> : button}
    </LightweightTooltip>
  );
}

(BundleExportButton as { displayName?: string }).displayName =
  "BundleExportButton";
