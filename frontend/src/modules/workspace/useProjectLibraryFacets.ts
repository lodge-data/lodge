import { useEffect, useState } from "react";
import { defineText, type LocalizedText } from "@/lib/i18n";
import { fetchProjectWorkspace, type WorkspaceFacet } from "./api";
import { ASSET_KINDS_ALLOWLIST } from "./projectWorkspaceFilters";

type LibraryFacetState =
  | { status: "loading" }
  | { status: "ready"; facets: WorkspaceFacet[] }
  | { status: "error"; message: LocalizedText };

export function useProjectLibraryFacets(
  projectId: string | undefined,
  includeArchived: boolean,
) {
  const [state, setState] = useState<LibraryFacetState>({ status: "loading" });

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    fetchProjectWorkspace(projectId, {
      kind: [...ASSET_KINDS_ALLOWLIST],
      limit: 1,
      offset: 0,
      include_total: false,
      include_facets: true,
      include_tag_facets: false,
      include_asset_details: false,
      include_thumbnails: false,
      include_live: false,
      include_archived: includeArchived,
      signal: controller.signal,
    })
      .then((response) => {
        if (controller.signal.aborted) return;
        const visibleKinds = new Set(ASSET_KINDS_ALLOWLIST);
        setState({
          status: "ready",
          facets: response.facets.filter((facet) =>
            visibleKinds.has(facet.kind),
          ),
        });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setState({
          status: "error",
          message:
            error instanceof Error
              ? error.message
              : defineText("Folder counts unavailable"),
        });
      });
    return () => controller.abort();
  }, [includeArchived, projectId]);

  return state;
}
