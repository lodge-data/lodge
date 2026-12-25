import { ApiRequestError } from "@/api/client";
import { fetchProjectWorkspace } from "@/modules/workspace/api";
import { searchAssets, type AssetSearchHit } from "./api";

/** Reuse the authorized Assets listing when the project index has no matches. */
export async function searchPaletteAssets(
  q: string,
  projectId: string | null,
  size: number,
  signal: AbortSignal,
): Promise<{ hits: AssetSearchHit[]; nameSearch: boolean }> {
  try {
    const result = await searchAssets({
      q, size, projectIds: projectId ? [projectId] : undefined, signal,
    });
    signal.throwIfAborted();
    if (result.hits.length || !projectId) {
      return { hits: result.hits, nameSearch: false };
    }
  } catch (error) {
    signal.throwIfAborted();
    if (
      !projectId ||
      (error instanceof Error && error.name === "AbortError") ||
      (error instanceof ApiRequestError && error.status >= 400 && error.status < 500)
    ) throw error;
  }
  const result = await fetchProjectWorkspace(projectId, {
    q, limit: size, signal,
    include_total: false,
    include_facets: false,
    include_tag_facets: false,
    include_asset_details: false,
    include_thumbnails: false,
    include_live: false,
    show_all_strata: true,
  });
  signal.throwIfAborted();
  return {
    nameSearch: true,
    hits: result.assets.map((asset) => ({
      id: asset.id, kind: asset.kind, name: asset.name,
      project_id: asset.project_id, owner_id: asset.owner_id,
      archived_at: asset.archived_at, quality_status: asset.quality_status,
      tags: asset.tags.map((tag) => tag.label),
      description: "", glossary_terms: [], score: 0,
    })),
  };
}
