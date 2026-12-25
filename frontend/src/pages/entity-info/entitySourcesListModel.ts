import type { EntitySourceListing } from "@/modules/network-analysis/types";

const SOURCE_PREVIEW_LIMIT = 60;

export function visibleEntitySources(
  sources: EntitySourceListing[],
  expanded: boolean,
): EntitySourceListing[] {
  return expanded ? sources : sources.slice(0, SOURCE_PREVIEW_LIMIT);
}
