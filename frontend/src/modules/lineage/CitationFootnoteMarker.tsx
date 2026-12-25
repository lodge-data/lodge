import type { Citation } from "@/modules/lineage/api";
import { CitationContextMenu } from "@/modules/lineage/CitationContextMenu";
import { CitationHoverPreview } from "@/modules/lineage/CitationHoverPreview";
import {
  buildCitationOpenHref,
  type CitationAttachedAsset,
} from "@/modules/lineage/citationLinks";
import { useI18n } from "@/lib/i18n";

interface CitationFootnoteMarkerProps {
  citation: Citation;
  /** 1-based footnote number assigned to this citation by the
   * enclosing document. Order is reading order — paragraph index
   * ascending, then position within paragraph. */
  number: number;
  projectId: string;
  attachedAsset?: CitationAttachedAsset;
  /** "inline" (default) wraps the marker in ``<sup>`` so it sits as a
   * raised footnote against surrounding running text — the right
   * posture for ``DocumentBodyCard``. "rail" drops the
   * ``<sup>`` so the marker baselines with neighbouring rail elements
   * (annotation brackets, comment chips) inside the reader gutter —
   * the right posture for ``ReaderCitationRail``. The
   * variant only changes the wrapping element; hover + context-menu
   * behavior is identical across variants. */
  variant?: "inline" | "rail";
}

/**
 * Footnote-style marker for a citation (lineage redesign).
 *
 * Renders ``[N]`` as a focusable button that opens
 * ``CitationHoverPreview`` on hover/focus and ``CitationContextMenu``
 * on right-click. Two variants:
 *
 * - ``inline`` (default): wraps in ``<sup>`` for inline-body use, so
 *   the marker reads like a published-paper footnote.
 * - ``rail``: no ``<sup>``, so the marker baselines with the rest of
 *   the rail content inside a gutter row.
 */
export function CitationFootnoteMarker({
  citation,
  number,
  projectId,
  attachedAsset,
  variant = "inline",
}: CitationFootnoteMarkerProps) {
  const { t: i18nT } = useI18n();
  const detailHref = buildCitationOpenHref(citation, projectId);
  const button = (
    <button
      type="button"
      className="rounded border selection-tint px-1 py-0.5 text-caption font-medium text-foreground hover:selection-glass focus:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      data-testid="citation-footnote-marker"
      aria-label={i18nT("Citation {value0}", { value0: number })}
      title={detailHref ? i18nT("Open citation") : undefined}
      onClick={() => {
        if (detailHref) window.location.assign(detailHref);
      }}
    >
      [{number}]
    </button>
  );
  const wrapped =
    variant === "inline" ? <sup className="ml-0.5">{button}</sup> : button;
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
        {wrapped}
      </CitationContextMenu>
    </CitationHoverPreview>
  );
}
