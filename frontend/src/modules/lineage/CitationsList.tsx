import { IconArrowLeft, IconArrowRight, IconRobot } from "@tabler/icons-react";
import type { Citation } from "@/modules/lineage/api";
import { CitationActions } from "@/modules/lineage/CitationActions";
import { CitationContextMenu } from "@/modules/lineage/CitationContextMenu";
import { CitationHoverPreview } from "@/modules/lineage/CitationHoverPreview";
import { citationLocatorFormatter } from "@/modules/lineage/citationSurfaces";
import { useAssetCitations } from "@/modules/lineage/useAssetCitations";
import type { AssetKind } from "@/modules/workspace/api";
import { formatAssetLabel } from "@/modules/workspace/format";
import { defineSourceText, useI18n } from "@/lib/i18n";

const VISIBLE_CITATION_ROWS = 8;

/**
 * Render citations attached to an asset (lineage redesign).
 *
 * Surfaces both incoming (``source -> this``) and outgoing
 * (``this -> target``) citation edges from the new
 * ``/api/assets/{kind}/{id}/citations`` endpoint. Designed to be
 * dropped into any asset's detail/inspector panel — entity
 * inspector is the first consumer; document inspector and the
 * network node detail panels can adopt the same
 * component without per-surface duplication.
 *
 * Each citation renders:
 *
 * - Direction arrow (incoming vs outgoing)
 * - edge_type as a small pill (cites, quotes_from, summarizes,
 *   evidence_for, contradicts, inspired_by)
 * - Other end's human-readable asset label
 * - Locator (source position) as a one-line summary when present
 * - Robot glyph on agent-emitted citations so the user can tell
 *   at a glance which were system / user-direct vs. agent
 *
 * Rows share the hover/context affordance used by inline footnotes:
 * open the cited location, edit/delete citations the current user
 * created, or flag another citation as wrong.
 */

interface CitationsListProps {
  kind: AssetKind;
  assetId: string;
  /** Project that owns the asset being inspected. Threaded to the
   * hover preview so it can build click-through links to the other
   * asset's detail surface via ``ASSET_KIND_META.detailPath``. */
  projectId: string;
  /** Optional click handler for navigating to the cited asset.
   * When omitted, the row is non-interactive. The expected
   * implementation in the entity surface is to route to the
   * other asset's detail view; document/network surfaces may
   * scroll to an anchor or open a different panel. */
  onNavigateToAsset?: (kind: AssetKind, id: string) => void;
  /** Hide citations already represented by a dedicated property surface. */
  excludeTargetProperty?: string;
}

export function CitationsList({
  kind,
  assetId,
  projectId,
  onNavigateToAsset,
  excludeTargetProperty,
}: CitationsListProps) {
  const { t: i18nT } = useI18n();
  const { citations, loading, error } = useAssetCitations(kind, assetId);
  const visibleCitations = citations?.filter(
    (citation) =>
      citationTargetProperty(citation) !== excludeTargetProperty?.toLowerCase(),
  );

  if (loading && citations === null) {
    return (
      <div data-testid="citations-loading" className="text-muted-foreground">
        {i18nT("Loading citations…")}
      </div>
    );
  }
  if (error) {
    return (
      <div data-testid="citations-error" className="text-destructive">
        {error}
      </div>
    );
  }
  if (!visibleCitations || visibleCitations.length === 0) {
    return (
      <div data-testid="citations-empty" className="text-muted-foreground">
        {i18nT("No citations recorded for this asset.")}
      </div>
    );
  }

  return (
    <div data-testid="citations-list" className="flex flex-col gap-1">
      {visibleCitations.slice(0, VISIBLE_CITATION_ROWS).map((c) => (
        <CitationRow
          key={c.edge_id}
          citation={c}
          attachedAsset={{ kind, id: assetId }}
          projectId={projectId}
          onNavigate={onNavigateToAsset}
        />
      ))}
      {visibleCitations.length > VISIBLE_CITATION_ROWS ? (
        <details className="group">
          <summary className="cursor-pointer rounded px-1 py-0.5 text-caption text-muted-foreground hover:bg-surface-hover hover:text-foreground">
            {i18nT("{value0} more citations", {
              value0: visibleCitations.length - VISIBLE_CITATION_ROWS,
            })}
          </summary>
          <div className="mt-1 flex flex-col gap-1">
            {visibleCitations.slice(VISIBLE_CITATION_ROWS).map((c) => (
              <CitationRow
                key={c.edge_id}
                citation={c}
                attachedAsset={{ kind, id: assetId }}
                projectId={projectId}
                onNavigate={onNavigateToAsset}
              />
            ))}
          </div>
        </details>
      ) : null}
    </div>
  );
}

function citationTargetProperty(citation: Citation): string | null {
  const locator = citation.target_locator;
  if (!locator || typeof locator !== "object" || Array.isArray(locator)) {
    return null;
  }
  const property = (locator as Record<string, unknown>).property;
  return typeof property === "string" ? property.toLowerCase() : null;
}

function CitationRow({
  citation,
  attachedAsset,
  projectId,
  onNavigate,
}: {
  citation: Citation;
  attachedAsset: { kind: AssetKind; id: string };
  projectId: string;
  onNavigate?: (kind: AssetKind, id: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const interactive = onNavigate !== undefined;
  const ArrowIcon =
    citation.direction === "incoming" ? IconArrowLeft : IconArrowRight;
  const sourceKind =
    citation.direction === "incoming"
      ? citation.other_kind
      : attachedAsset.kind;
  const targetKind =
    citation.direction === "incoming"
      ? attachedAsset.kind
      : citation.other_kind;
  const sourceLocator = citationLocatorFormatter(sourceKind)(citation.locator);
  const targetLocator = citationLocatorFormatter(targetKind)(
    citation.target_locator,
  );
  const otherLabel = citation.accessible
    ? formatAssetLabel(
        citation.other_name,
        citation.other_kind,
        citation.other_id,
      )
    : defineSourceText("Restricted asset");
  const isAgent = citation.emitter_kind === "agent";
  const rowTitle = [
    compactEdgeType(citation.edge_type),
    citation.other_kind.replace(/_/g, " "),
    otherLabel,
    sourceLocator ? `source: ${sourceLocator}` : null,
    targetLocator ? `target: ${targetLocator}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const baseClass =
    "flex h-7 min-w-0 flex-1 items-center gap-1.5 overflow-hidden rounded px-1 text-left";
  const interactiveClass = interactive ? "hover:bg-surface-hover cursor-pointer" : "";

  const content = (
    <>
      <ArrowIcon
        size={10}
        className="shrink-0 text-muted-foreground"
        aria-label={citation.direction}
      />
      <span
        className="shrink-0 rounded bg-muted px-1 py-0.5 text-caption text-muted-foreground"
        data-testid="citation-edge-type"
        title={citation.edge_type.replace(/_/g, " ")}
      >
        {compactEdgeType(citation.edge_type)}
      </span>
      <span className="min-w-0 flex-1 truncate text-xs font-medium">
        {otherLabel}
      </span>
      {isAgent && (
        <IconRobot
          size={10}
          className="shrink-0 text-muted-foreground"
          aria-label={i18nT("emitted by agent")}
        />
      )}
    </>
  );

  const rowContent = interactive ? (
    <button
      type="button"
      onClick={() => onNavigate(citation.other_kind, citation.other_id)}
      className={`${baseClass} ${interactiveClass}`}
      title={rowTitle}
    >
      {content}
    </button>
  ) : (
    <div className={baseClass} tabIndex={0} title={rowTitle}>
      {content}
    </div>
  );
  const row = (
    <div
      className="flex min-w-0 items-center gap-1 rounded px-1 py-0.5 hover:bg-surface-hover"
      data-testid="citation-row"
    >
      {rowContent}
      <CitationActions
        citation={citation}
        projectId={projectId}
        attachedAsset={attachedAsset}
        compact
      />
    </div>
  );

  // Wrap the row in the hover preview so hover or keyboard focus
  // surfaces the source's display name, kind badge, locator summary,
  // and a click-through link. The popover is the same primitive
  // the per-surface citation pills reuse.
  return (
    <CitationHoverPreview
      citation={citation}
      projectId={projectId}
      attachedAsset={attachedAsset}
    >
      <CitationContextMenu
        citation={citation}
        projectId={projectId}
        attachedAsset={attachedAsset}
      >
        {row}
      </CitationContextMenu>
    </CitationHoverPreview>
  );
}

function compactEdgeType(edgeType: string): string {
  switch (edgeType) {
    case "quotes_from":
      return "quotes";
    case "evidence_for":
      return "evidence";
    case "contradicts":
      return "contra";
    case "inspired_by":
      return "inspired";
    default:
      return edgeType.replace(/_/g, " ");
  }
}

// Locator formatting moved to ``citationSurfaces.ts``'s per-kind
// registry — the source-asset's kind decides how to render its own
// sub-asset locator (¶17 for documents, "row 5" for datatables,
// "seg abc123" for QDA, etc.). Adding a new AssetKind that wants
// custom locator display means registering it in CITATION_KIND_REGISTRY;
// the parity test catches missing entries at CI time.
