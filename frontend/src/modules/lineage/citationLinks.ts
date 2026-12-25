import type { Citation } from "@/modules/lineage/api";
import type { AssetKind } from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { AssetLocatorPayload } from "@/modules/workspace/assetLocators";

export interface CitationAttachedAsset {
  kind: AssetKind;
  id: string;
}

export interface CitationSides {
  sourceAsset: CitationAttachedAsset | null;
  citingAsset: CitationAttachedAsset | null;
}

export function citationNavigatedLocator(
  citation: Citation,
): AssetLocatorPayload {
  return citation.direction === "incoming"
    ? citation.locator
    : citation.target_locator;
}

export function buildCitationOpenHref(
  citation: Citation,
  projectId: string,
): string | null {
  if (!citation.accessible) return null;
  const meta = getAssetKindMeta(citation.other_kind);
  const locator = citationNavigatedLocator(citation);
  const pathBuilder = meta.locationPath ?? meta.detailPath;
  return pathBuilder(projectId, citation.other_id, locator);
}

export function citationSides(
  citation: Citation,
  attachedAsset?: CitationAttachedAsset,
): CitationSides {
  if (citation.direction === "incoming") {
    return {
      sourceAsset: { kind: citation.other_kind, id: citation.other_id },
      citingAsset: attachedAsset ?? null,
    };
  }
  return {
    sourceAsset: attachedAsset ?? null,
    citingAsset: { kind: citation.other_kind, id: citation.other_id },
  };
}
