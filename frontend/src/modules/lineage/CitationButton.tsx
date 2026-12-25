import { IconQuote } from "@tabler/icons-react";
import type { VariantProps } from "class-variance-authority";
import { lazy, Suspense, useCallback, useState } from "react";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Dialog,
  DialogTrigger,
} from "@/components/ui/dialog";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import type { AssetKind } from "@/modules/workspace/api";
import { ASSET_KIND_META } from "@/modules/workspace/assetKindMeta";
import { defineSourceText } from "@/lib/i18n";
import type { CitationCreated } from "./api";

const LazyCitationDialogContent = lazy(() =>
  import("./CitationDialogContent").then((module) => ({
    default: module.CitationDialogContent,
  })),
);

interface Props {
  /** The asset the citation is *from* (where the citation will live).
   * ``id`` accepts ``undefined`` so callers don't have to guard on
   * ``useParams`` typing — the component renders nothing until both
   * fields are present, matching the ``AssetShareButton`` convention. */
  citingAsset: { kind: AssetKind; id: string | undefined };
  /** Optional callback fired after a successful POST, with the new
   * edge. Parents can use it to refresh their citations panel. */
  onCreated?: (edge: CitationCreated) => void;
  /** Trigger button variant. Defaults to ``"outline"`` for info/hub
   * pages; workspace headers pass ``"ghost"`` to blend with the
   * surrounding action buttons (Publish, Reload, Sync from source,
   * etc. all render ghost in those headers). */
  triggerVariant?: VariantProps<typeof buttonVariants>["variant"];
  /** Trigger button size. Defaults to ``"sm"``; workspace headers
   * with denser action bars (spreadsheet / network)
   * pass ``"xs"`` so the cite button matches the chip-sized
   * neighbors. */
  triggerSize?: VariantProps<typeof buttonVariants>["size"];
  /** Optional custom trigger label. Defaults to "Cite source". */
  triggerLabel?: string;
  /** Dense workspace bars can show icon-only while preserving labels for assistive tech. */
  iconOnly?: boolean;
  /** Optional controlled open state for workspace command dispatchers. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

/** Shared cite-source affordance.
 *
 * The hot path stays intentionally small: first paint only pays for the trigger.
 * The picker, existing-citation list, hover preview, and mutation controls load
 * after the dialog opens.
 */
export function CitationButton({
  citingAsset,
  onCreated,
  triggerVariant = "outline",
  triggerSize = "sm",
  triggerLabel = defineSourceText("Cite source"),
  iconOnly = false,
  open: controlledOpen,
  onOpenChange,
}: Props) {
  const { activeProjectId } = useActiveProject();
  const entitlements = useProjectEntitlements(activeProjectId);
  const meta = ASSET_KIND_META[citingAsset.kind];
  const citable = meta?.citable ?? false;
  const citingId = citingAsset.id;
  const [internalOpen, setInternalOpen] = useState(false);
  const open = controlledOpen ?? internalOpen;
  const setOpen = useCallback(
    (next: boolean) => {
      if (controlledOpen === undefined) setInternalOpen(next);
      onOpenChange?.(next);
    },
    [controlledOpen, onOpenChange],
  );

  if (!citable || !citingId || !entitlements.has("asset.write.content")) return null;

  const effectiveSize = iconOnly
    ? triggerSize === "xs"
      ? "icon-xs"
      : "icon-sm"
    : triggerSize;
  const trigger = (
    <Button
      variant={triggerVariant}
      size={effectiveSize}
      data-testid="citation-button"
      aria-label={triggerLabel}
      title={triggerLabel}
    >
      <IconQuote className={triggerSize === "xs" ? "h-3 w-3" : "h-3.5 w-3.5"} />
      {!iconOnly && triggerLabel}
    </Button>
  );

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      {iconOnly ? (
        <LightweightTooltip label={triggerLabel}>
          <DialogTrigger asChild>{trigger}</DialogTrigger>
        </LightweightTooltip>
      ) : (
        <DialogTrigger asChild>{trigger}</DialogTrigger>
      )}
      {open ? (
        <Suspense fallback={null}>
          <LazyCitationDialogContent
            citingAsset={{ kind: citingAsset.kind, id: citingId }}
            onCreated={onCreated}
          />
        </Suspense>
      ) : null}
    </Dialog>
  );
}

(CitationButton as { displayName?: string }).displayName = "CitationButton";
