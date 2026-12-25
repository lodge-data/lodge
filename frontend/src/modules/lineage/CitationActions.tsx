import {
  IconEdit,
  IconExternalLink,
  IconMapPin,
  IconTrash,
} from "@tabler/icons-react";
import { type MouseEvent, useState } from "react";
import { Button } from "@/components/ui/button";
import type { Citation } from "@/modules/lineage/api";
import { deleteCitation } from "@/modules/lineage/api";
import { CitationEditDialog } from "@/modules/lineage/CitationEditDialog";
import {
  buildCitationOpenHref,
  citationSides,
  type CitationAttachedAsset,
} from "@/modules/lineage/citationLinks";
import { emitCitationChanged } from "@/modules/lineage/citationEvents";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { useAuth } from "@/providers/AuthProvider";
import { useConfirm } from "@/providers/ConfirmProvider";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import { buildPickModeSearch } from "./usePickMode";
import { useI18n } from "@/lib/i18n";

interface CitationActionsProps {
  citation: Citation;
  projectId: string;
  attachedAsset?: CitationAttachedAsset;
  compact?: boolean;
}

export function CitationActions({
  citation,
  projectId,
  attachedAsset,
  compact = false,
}: CitationActionsProps) {
  const { t: i18nT } = useI18n();
  const [editOpen, setEditOpen] = useState(false);
  const confirm = useConfirm();
  const { user } = useAuth();
  const detailHref = buildCitationOpenHref(citation, projectId);
  const isMine =
    citation.emitter_kind === "user_direct" &&
    user?.user_id != null &&
    citation.created_by === user.user_id;
  const sides = citationSides(citation, attachedAsset);
  const sourceMeta = sides.sourceAsset
    ? getAssetKindMeta(sides.sourceAsset.kind)
    : null;
  const canChangeLocation =
    isMine &&
    citation.accessible &&
    sides.sourceAsset !== null &&
    sides.citingAsset !== null &&
    sourceMeta !== null &&
    sourceMeta.pickMode !== "none";
  const changeLocationBase =
    canChangeLocation && sourceMeta && sides.sourceAsset
      ? (sourceMeta.pickPath?.(projectId, sides.sourceAsset.id) ??
        sourceMeta.detailPath(projectId, sides.sourceAsset.id))
      : null;
  const changeLocationHref =
    changeLocationBase && sides.citingAsset
      ? `${changeLocationBase}${buildPickModeSearch({
          citingAsset: sides.citingAsset,
          edgeType: citation.edge_type,
          editEdgeId: citation.edge_id,
        })}`
      : null;
  const buttonSize: "icon-xs" | "xs" = compact ? "icon-xs" : "xs";
  const labelClass = compact ? "sr-only" : "";

  const stopAction = (
    event: MouseEvent<HTMLAnchorElement | HTMLButtonElement>,
  ) => {
    event.stopPropagation();
  };

  const handleDelete = async (
    event: MouseEvent<HTMLButtonElement>,
  ): Promise<void> => {
    stopAction(event);
    const ok = await confirm({
      title: i18nT("Delete citation?"),
      description: i18nT(
        "This removes the citation from every surface that shows it.",
      ),
      confirmLabel: i18nT("Delete"),
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await deleteCitation(citation.edge_id);
      emitCitationChanged(citation.edge_id);
      showSuccessToast("Citation deleted");
    } catch (err) {
      showErrorToast(
        err instanceof Error ? err.message : "Failed to delete citation",
      );
    }
  };

  if (!detailHref && !isMine) return null;

  return (
    <>
      <span
        className="inline-flex shrink-0 items-center gap-1"
        data-testid="citation-actions"
      >
        {detailHref ? (
          <Button asChild variant="outline" size={buttonSize}>
            <a
              href={detailHref}
              onClick={stopAction}
              title={i18nT("Open citation")}
              data-testid="citation-action-open"
            >
              <IconExternalLink size={12} aria-hidden />
              <span className={labelClass}>{i18nT("Open")}</span>
            </a>
          </Button>
        ) : null}
        {isMine ? (
          <>
            <Button
              type="button"
              variant="ghost"
              size={buttonSize}
              onClick={(event) => {
                stopAction(event);
                setEditOpen(true);
              }}
              title={i18nT("Edit citation")}
              data-testid="citation-action-edit"
            >
              <IconEdit size={12} aria-hidden />
              <span className={labelClass}>{i18nT("Edit")}</span>
            </Button>
            {changeLocationHref ? (
              <Button asChild variant="ghost" size={buttonSize}>
                <a
                  href={changeLocationHref}
                  onClick={stopAction}
                  title={i18nT("Change citation location")}
                  data-testid="citation-action-location"
                >
                  <IconMapPin size={12} aria-hidden />
                  <span className={labelClass}>{i18nT("Location")}</span>
                </a>
              </Button>
            ) : null}
            <Button
              type="button"
              variant="ghost"
              size={buttonSize}
              className="text-destructive hover:text-destructive"
              onClick={(event) => void handleDelete(event)}
              title={i18nT("Delete citation")}
              data-testid="citation-action-delete"
            >
              <IconTrash size={12} aria-hidden />
              <span className={labelClass}>{i18nT("Delete")}</span>
            </Button>
          </>
        ) : null}
      </span>
      <CitationEditDialog
        citation={citation}
        attachedAsset={attachedAsset}
        open={editOpen}
        onOpenChange={setEditOpen}
      />
    </>
  );
}
