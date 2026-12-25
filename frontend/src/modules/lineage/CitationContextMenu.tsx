import {
  IconAlertTriangle,
  IconClipboardCheck,
  IconCopy,
  IconEdit,
  IconExternalLink,
  IconMapPin,
  IconTrash,
} from "@tabler/icons-react";
import { type ReactNode, useState } from "react";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuLabel,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import type { Citation } from "@/modules/lineage/api";
import { deleteCitation } from "@/modules/lineage/api";
import { CitationCorrectionDialog } from "@/modules/lineage/CitationCorrectionDialog";
import { CitationEditDialog } from "@/modules/lineage/CitationEditDialog";
import {
  buildCitationOpenHref,
  citationSides,
  type CitationAttachedAsset,
} from "@/modules/lineage/citationLinks";
import { emitCitationChanged } from "@/modules/lineage/citationEvents";
import { citationLocatorFormatter } from "@/modules/lineage/citationSurfaces";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useAuth } from "@/providers/AuthProvider";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { formatAssetLabel } from "@/modules/workspace/format";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import { buildPickModeSearch } from "./usePickMode";
import { useI18n } from "@/lib/i18n";

interface CitationContextMenuProps {
  citation: Citation;
  /** Project owning the asset the citation is attached to. Used to
   * build the "Open source" click-through via ``detailPath``. */
  projectId: string;
  /** The element the user right-clicks to open the menu. Typically
   * the same trigger ``CitationHoverPreview`` wraps — that way one
   * element exposes hover, focus, AND right-click affordances. */
  children: ReactNode;
  /** The asset whose surface is rendering this citation. Needed for
   * edit-location navigation when the current surface is the source
   * side of an outgoing citation. */
  attachedAsset?: CitationAttachedAsset;
}

/**
 * Right-click context menu for any citation-attributed UI surface
 * (lineage redesign).
 *
 * Cross-surface "where does this come from?" affordance: footnote
 * markers, per-property pills, and citation rows all wrap their
 * trigger in this component so a user can right-click anywhere
 * citation provenance is shown and get the same actions —
 * navigate to the source, copy a reference identifier, or read
 * the locator summary.
 *
 * The menu coexists with ``CitationHoverPreview``: both wrap the
 * same trigger element and Radix handles the interaction
 * disambiguation (hover/focus → hover-card; right-click → context
 * menu). They don't fight because the hover-card opens on
 * pointermove + focus and the context menu opens on contextmenu.
 *
 * Cross-project redaction: when ``accessible=false`` the backend
 * has already nulled ``other_name``. The menu
 * suppresses the "Open source" action so the user can't follow
 * a link to a project they can't reach, and the header label
 * renders "Inaccessible source" instead of leaking the redacted
 * name.
 */
export function CitationContextMenu({
  citation,
  projectId,
  children,
  attachedAsset,
}: CitationContextMenuProps) {
  const { t: i18nT } = useI18n();
  const [copied, setCopied] = useState(false);
  const [correctionOpen, setCorrectionOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const confirm = useConfirm();
  const { user } = useAuth();
  const meta = getAssetKindMeta(citation.other_kind);
  // Locator is meaningful only when the queried asset is the
  // DOWNSTREAM endpoint (incoming citation), pointing back at a
  // position inside the upstream source. Mirrors the convention
  // in ``CitationsList`` and ``CitationHoverPreview``.
  const sourceKind =
    citation.direction === "incoming"
      ? citation.other_kind
      : attachedAsset?.kind;
  const locatorSummary = sourceKind
    ? citationLocatorFormatter(sourceKind)(citation.locator)
    : null;
  const displayName = citation.accessible
    ? formatAssetLabel(
        citation.other_name,
        citation.other_kind,
        citation.other_id,
      )
    : "Restricted source";
  const detailHref = buildCitationOpenHref(citation, projectId);
  const isMine =
    citation.emitter_kind === "user_direct" &&
    user?.user_id != null &&
    citation.created_by === user.user_id;
  const sides = citationSides(citation, attachedAsset);
  const canChangeLocation =
    isMine &&
    citation.accessible &&
    sides.sourceAsset !== null &&
    sides.citingAsset !== null &&
    getAssetKindMeta(sides.sourceAsset.kind).pickMode !== "none";
  const sourceMeta = sides.sourceAsset
    ? getAssetKindMeta(sides.sourceAsset.kind)
    : null;
  const changeLocationBase =
    sourceMeta && sides.sourceAsset
      ? (sourceMeta.pickPath?.(projectId, sides.sourceAsset.id) ??
        sourceMeta.detailPath(projectId, sides.sourceAsset.id))
      : null;
  const changeLocationHref =
    canChangeLocation && changeLocationBase && sides.citingAsset
      ? `${changeLocationBase}${buildPickModeSearch({
          citingAsset: sides.citingAsset,
          edgeType: citation.edge_type,
          editEdgeId: citation.edge_id,
        })}`
      : null;

  const handleCopyReference = async () => {
    try {
      await navigator.clipboard.writeText(citation.edge_id);
      setCopied(true);
      // Reset back to the default label after a short while so a
      // user can copy multiple references in a row and still see
      // the affordance refresh.
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard write can fail in restricted browser contexts
      // (no user gesture, no clipboard permission). Stay silent —
      // the menu already closed on item-select and the user can
      // retry. No toast to avoid noise on a non-actionable error.
    }
  };

  const handleDelete = async () => {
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

  return (
    <>
      <ContextMenu>
        <ContextMenuTrigger asChild>{children}</ContextMenuTrigger>
        <ContextMenuContent
          data-testid="citation-context-menu"
          className="w-64"
        >
          <ContextMenuLabel className="flex flex-col gap-0.5">
            <span
              className="truncate font-medium text-foreground"
              title={displayName}
            >
              {displayName}
            </span>
            <span className="flex items-center gap-2 text-caption text-muted-foreground">
              <span>{i18nT(meta.displayName)}</span>
              {locatorSummary ? <span>· {locatorSummary}</span> : null}
            </span>
          </ContextMenuLabel>
          <ContextMenuSeparator />
          {detailHref ? (
            <ContextMenuItem
              // Open in a new tab so the user keeps their current
              // surface (reader, graph, entity page) visible while
              // following the citation. Same posture as the
              // ``CitationHoverPreview`` link.
              onSelect={() =>
                window.open(detailHref, "_blank", "noopener,noreferrer")
              }
              data-testid="citation-context-open-source"
            >
              <IconExternalLink size={12} aria-hidden />
              {i18nT("Open source")}
            </ContextMenuItem>
          ) : null}
          {changeLocationHref ? (
            <ContextMenuItem
              onSelect={() => window.location.assign(changeLocationHref)}
              data-testid="citation-context-change-location"
            >
              <IconMapPin size={12} aria-hidden />
              {i18nT("Change location")}
            </ContextMenuItem>
          ) : null}
          <ContextMenuItem
            onSelect={(event) => {
              event.preventDefault();
              void handleCopyReference();
            }}
            data-testid="citation-context-copy-reference"
          >
            {copied ? (
              <IconClipboardCheck size={12} aria-hidden />
            ) : (
              <IconCopy size={12} aria-hidden />
            )}
            {copied ? i18nT("Copied") : i18nT("Copy citation reference")}
          </ContextMenuItem>
          <ContextMenuSeparator />
          {isMine ? (
            <>
              <ContextMenuItem
                onSelect={() => setEditOpen(true)}
                data-testid="citation-context-edit"
              >
                <IconEdit size={12} aria-hidden />
                {i18nT("Edit citation")}
              </ContextMenuItem>
              <ContextMenuItem
                onSelect={(event) => {
                  event.preventDefault();
                  void handleDelete();
                }}
                className="text-destructive focus:text-destructive"
                data-testid="citation-context-delete"
              >
                <IconTrash size={12} aria-hidden />
                {i18nT("Delete citation")}
              </ContextMenuItem>
              <ContextMenuSeparator />
            </>
          ) : null}
          <ContextMenuItem
            onSelect={() => setCorrectionOpen(true)}
            data-testid="citation-context-flag-wrong"
          >
            <IconAlertTriangle size={12} aria-hidden />
            {i18nT("Flag as wrong")}
          </ContextMenuItem>
        </ContextMenuContent>
      </ContextMenu>
      <CitationCorrectionDialog
        citation={citation}
        open={correctionOpen}
        onOpenChange={setCorrectionOpen}
      />
      <CitationEditDialog
        citation={citation}
        attachedAsset={attachedAsset}
        open={editOpen}
        onOpenChange={setEditOpen}
      />
    </>
  );
}
