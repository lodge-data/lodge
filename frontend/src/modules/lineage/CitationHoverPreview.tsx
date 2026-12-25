import {
  IconEdit,
  IconExternalLink,
  IconMapPin,
  IconRobot,
  IconTrash,
} from "@tabler/icons-react";
import { type MouseEvent, type ReactNode, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from "@/components/ui/hover-card";
import type { Citation } from "@/modules/lineage/api";
import { deleteCitation } from "@/modules/lineage/api";
import { CitationEditDialog } from "@/modules/lineage/CitationEditDialog";
import {
  buildCitationOpenHref,
  citationSides,
  type CitationAttachedAsset,
} from "@/modules/lineage/citationLinks";
import { emitCitationChanged } from "@/modules/lineage/citationEvents";
import { citationLocatorFormatter } from "@/modules/lineage/citationSurfaces";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { formatAssetLabel } from "@/modules/workspace/format";
import { useAuth } from "@/providers/AuthProvider";
import { useConfirm } from "@/providers/ConfirmProvider";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import { buildPickModeSearch } from "./usePickMode";
import { useI18n } from "@/lib/i18n";

/**
 * Hover-revealing preview for a citation row (lineage redesign).
 *
 * Wraps any trigger element in a Radix HoverCard whose content shows
 * the cited/citing asset's display name, kind badge, locator summary,
 * and a click-through link to the asset's detail surface. The trigger
 * stays whatever the consumer rendered before — the popover overlays
 * on hover or keyboard focus, so consumers replace nothing and the
 * existing accessibility story is preserved.
 *
 * The optional ``excerpt`` slot lets per-surface integrations supply
 * kind-aware content (a paragraph of document text near the locator,
 * the row's first few column values for a datatable, etc.). Per-kind
 * fetchers live in the consuming surface — this primitive just renders
 * whatever React node it's handed. The slot is null in the v1 ship
 * so the popover degrades to name + kind + locator + click-through
 * across every kind without per-kind enrichment.
 *
 * The component is also the building block for the right-click
 * "where does this come from?" menu — that surface will reuse the
 * same content layout inside a context-menu portal instead of a
 * hover-card portal.
 */

export interface CitationHoverPreviewProps {
  citation: Citation;
  /** ID of the project that owns the asset the citation is attached
   * to. Used to build the click-through link via ``detailPath``. */
  projectId: string;
  /** The element that opens the popover on hover/focus. Typically a
   * span/button rendering the locator summary or an inline marker. */
  children: ReactNode;
  /** Optional kind-aware excerpt (e.g. document paragraph text). When
   * absent, the popover shows name + kind + locator only. */
  excerpt?: ReactNode;
  /** Asset whose surface is rendering this citation. Used by the edit
   * dialog to resolve source/claim sides for locator-clearing actions. */
  attachedAsset?: CitationAttachedAsset;
}

export function CitationHoverPreview({
  citation,
  projectId,
  children,
  excerpt,
  attachedAsset,
}: CitationHoverPreviewProps) {
  const { t: i18nT } = useI18n();
  const [editOpen, setEditOpen] = useState(false);
  const confirm = useConfirm();
  const { user } = useAuth();
  // The locator on a citation edge describes WHERE in the SOURCE the
  // fact came from. The source is whichever end isn't the queried
  // asset — ``other_kind`` on incoming edges (upstream is the
  // source), and the queried asset on outgoing edges (the source is
  // the asset itself, with the popover acting as a redirect to its
  // target's locator). Mirrors the same logic in CitationsList.
  const sourceKind =
    citation.direction === "incoming"
      ? citation.other_kind
      : attachedAsset?.kind;
  const locatorSummary = sourceKind
    ? citationLocatorFormatter(sourceKind)(citation.locator)
    : null;
  const meta = getAssetKindMeta(citation.other_kind);
  const KindIcon = meta.Icon;
  const isAgent = citation.emitter_kind === "agent";

  // Cross-project citations are redacted by the backend
  // (``accessible=false``, ``other_name=null``). Don't render the
  // name or the click-through link in that case — the popover
  // surfaces the bare kind badge + a placeholder line so the user
  // sees "this asset cites something in a project I can't reach"
  // without leaking the sibling project's metadata.
  const displayName = citation.accessible
    ? formatAssetLabel(
        citation.other_name,
        citation.other_kind,
        citation.other_id,
      )
    : "Restricted asset";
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

  const stopAction = (event: MouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
  };

  const handleDelete = async (event: MouseEvent<HTMLButtonElement>) => {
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

  return (
    <>
      <HoverCard openDelay={200} closeDelay={120}>
        <HoverCardTrigger asChild>{children}</HoverCardTrigger>
        <HoverCardContent
          align="start"
          data-testid="citation-hover-content"
          className="w-72"
        >
          <div className="flex flex-col gap-2">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <KindIcon
                  size={14}
                  className={`shrink-0 ${meta.accentTextClass}`}
                  aria-hidden
                />
                <span
                  className="truncate font-medium"
                  data-testid="citation-hover-name"
                  title={displayName}
                >
                  {displayName}
                </span>
              </div>
              {isAgent && (
                <IconRobot
                  size={12}
                  className="shrink-0 text-muted-foreground"
                  aria-label={i18nT("emitted by agent")}
                />
              )}
            </div>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span
                className={meta.badgeClass + " rounded px-1.5 py-0.5 border"}
              >
                {i18nT(meta.displayName)}
              </span>
              {locatorSummary && (
                <span data-testid="citation-hover-locator">
                  {locatorSummary}
                </span>
              )}
            </div>
            {excerpt && citation.accessible && (
              <div
                className="text-xs text-muted-foreground line-clamp-3"
                data-testid="citation-hover-excerpt"
              >
                {excerpt}
              </div>
            )}
            {detailHref || isMine ? (
              <div className="flex flex-wrap items-center gap-1 pt-1">
                {detailHref ? (
                  <Button asChild variant="outline" size="xs">
                    <a
                      href={detailHref}
                      // Open in a new tab so the user keeps the citation's
                      // surface (reader pane, network graph, entity page)
                      // visible while inspecting the source. ``rel`` blocks
                      // the new tab from accessing ``window.opener`` and
                      // suppresses Referer leakage to the source's route.
                      target="_blank"
                      rel="noopener noreferrer"
                      data-testid="citation-hover-link"
                    >
                      <IconExternalLink size={12} aria-hidden />
                      {i18nT("Open")}
                    </a>
                  </Button>
                ) : null}
                {isMine ? (
                  <>
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      onClick={(event) => {
                        stopAction(event);
                        setEditOpen(true);
                      }}
                      data-testid="citation-hover-edit"
                    >
                      <IconEdit size={12} aria-hidden />
                      {i18nT("Edit")}
                    </Button>
                    {changeLocationHref ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        onClick={(event) => {
                          stopAction(event);
                          window.location.assign(changeLocationHref);
                        }}
                        data-testid="citation-hover-change-location"
                      >
                        <IconMapPin size={12} aria-hidden />
                        {i18nT("Location")}
                      </Button>
                    ) : null}
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      className="text-destructive hover:text-destructive"
                      onClick={handleDelete}
                      data-testid="citation-hover-delete"
                    >
                      <IconTrash size={12} aria-hidden />
                      {i18nT("Delete")}
                    </Button>
                  </>
                ) : null}
              </div>
            ) : (
              <div
                className="text-xs text-muted-foreground italic"
                data-testid="citation-hover-redacted"
              >
                {i18nT("You don't have access to the source's project.")}
              </div>
            )}
          </div>
        </HoverCardContent>
      </HoverCard>
      <CitationEditDialog
        citation={citation}
        attachedAsset={attachedAsset}
        open={editOpen}
        onOpenChange={setEditOpen}
      />
    </>
  );
}
