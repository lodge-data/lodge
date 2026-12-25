import { IconRobot } from "@tabler/icons-react";
import type { Citation } from "@/modules/lineage/api";
import { CitationActions } from "@/modules/lineage/CitationActions";
import { CitationContextMenu } from "@/modules/lineage/CitationContextMenu";
import { CitationHoverPreview } from "@/modules/lineage/CitationHoverPreview";
import { buildCitationOpenHref } from "@/modules/lineage/citationLinks";
import type { CitationAttachedAsset } from "@/modules/lineage/citationLinks";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface PropertyCitationPillsProps {
  citations: Citation[];
  projectId: string;
  attachedAsset?: CitationAttachedAsset;
}

/**
 * Inline "from [source]" pills for a single entity attribute
 * (lineage redesign). Rendered immediately below the property
 * value via ``PropertiesList``'s ``decorateValue`` slot so the
 * source attribution sits next to the value it's vouching for, not
 * buried in the bottom citations list.
 *
 * Each pill wraps in :class:`CitationHoverPreview`
 * so hover reveals the source's full name, kind badge,
 * locator summary, and click-through link to the source asset.
 * Agent-emitted citations get a small robot glyph the user can
 * scan to distinguish them from system/user-direct ones — same
 * convention :class:`CitationsList` uses.
 */
export function PropertyCitationPills({
  citations,
  projectId,
  attachedAsset,
}: PropertyCitationPillsProps) {
  const { t: i18nT } = useI18n();
  if (citations.length === 0) return null;
  return (
    <div
      className="mt-1 flex flex-wrap gap-1"
      data-testid="property-citation-pills"
    >
      {citations.map((c) => {
        const meta = getAssetKindMeta(c.other_kind);
        const isAgent = c.emitter_kind === "agent";
        // Redact the source name when the caller can't reach the
        // owning project — the backend already nulls ``other_name``
        // for that case, but pulling the placeholder here keeps the
        // pill label honest.
        const label = c.accessible
          ? (c.other_name ?? meta.displayName)
          : defineSourceText("Inaccessible source");
        const href = buildCitationOpenHref(c, projectId);
        const pill = href ? (
          <a
            href={href}
            className={`${meta.badgeClass} inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption focus:outline-none focus-visible:ring-2`}
            data-testid="property-citation-pill"
          >
            <span className="text-muted-foreground">{i18nT("from")}</span>
            <span className="truncate max-w-32" title={i18nT(label)}>
              {i18nT(label)}
            </span>
            {isAgent && (
              <IconRobot
                size={10}
                className="shrink-0 text-muted-foreground"
                aria-label={i18nT("emitted by agent")}
              />
            )}
          </a>
        ) : (
          <span
            className={`${meta.badgeClass} inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption focus:outline-none focus-visible:ring-2`}
            data-testid="property-citation-pill"
            tabIndex={0}
          >
            <span className="text-muted-foreground">{i18nT("from")}</span>
            <span className="truncate max-w-32" title={i18nT(label)}>
              {i18nT(label)}
            </span>
            {isAgent && (
              <IconRobot
                size={10}
                className="shrink-0 text-muted-foreground"
                aria-label={i18nT("emitted by agent")}
              />
            )}
          </span>
        );
        return (
          <span key={c.edge_id} className="inline-flex items-center gap-0.5">
            <CitationHoverPreview
              citation={c}
              projectId={projectId}
              attachedAsset={attachedAsset}
            >
              <CitationContextMenu
                citation={c}
                projectId={projectId}
                attachedAsset={attachedAsset}
              >
                {pill}
              </CitationContextMenu>
            </CitationHoverPreview>
            <CitationActions
              citation={c}
              projectId={projectId}
              attachedAsset={attachedAsset}
              compact
            />
          </span>
        );
      })}
    </div>
  );
}
