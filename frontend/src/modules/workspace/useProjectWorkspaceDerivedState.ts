import { useEffect, useMemo } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { OwnerOption } from "@/modules/workspace/FilterBar";
import type { GroupBy } from "@/modules/workspace/savedViews";
import type { AssetGroup } from "@/modules/workspace/VirtualAssetList";
import type { AssetDescriptor, WorkspaceFacet } from "@/modules/workspace/api";
import { selectionKey } from "@/modules/workspace/format";
import { groupAssets } from "@/modules/workspace/grouping";
import { useProjectOwnerNames } from "@/modules/workspace/useProjectOwnerNames";
import {
  STATIC_WORKSPACE_FACETS,
  type LoadState,
} from "@/modules/workspace/projectWorkspaceState";

export function useProjectWorkspaceDerivedState({
  state,
  groupBy,
  projectId,
  activeAssetKey,
  setActiveAssetKey,
}: {
  state: LoadState;
  groupBy: GroupBy;
  projectId: string | null;
  activeAssetKey: string | null;
  setActiveAssetKey: Dispatch<SetStateAction<string | null>>;
}): {
  owners: OwnerOption[];
  stateAssets: AssetDescriptor[] | null;
  stateFacets: WorkspaceFacet[];
  groups: AssetGroup[] | null;
  displayOrder: AssetDescriptor[];
  activeAsset: AssetDescriptor | null;
} {
  const stateAssets = state.status === "ready" ? state.assets : null;
  const stateFacets =
    state.status === "ready" && state.data.facets.length > 0
      ? state.data.facets
      : STATIC_WORKSPACE_FACETS;

  const ownerName = useProjectOwnerNames(projectId);

  const owners: OwnerOption[] = useMemo(() => {
    if (!stateAssets) return [];
    const seen = new Map<string, OwnerOption>();
    for (const asset of stateAssets) {
      if (asset.owner_id && !seen.has(asset.owner_id)) {
        seen.set(asset.owner_id, {
          id: asset.owner_id,
          // A sliced uuid names nobody; it is only reached when the owner is
          // no longer a member of this project.
          display_name: ownerName(asset.owner_id) ?? asset.owner_id.slice(0, 8),
        });
      }
    }
    return [...seen.values()];
  }, [stateAssets, ownerName]);

  const groups = useMemo(() => {
    if (!stateAssets) return null;
    return groupAssets(stateAssets, groupBy, stateFacets, ownerName);
  }, [stateAssets, stateFacets, groupBy, ownerName]);

  const displayOrder = useMemo<AssetDescriptor[]>(() => {
    if (!stateAssets) return [];
    if (!groups) return stateAssets;
    return groups.flatMap((g) => g.assets);
  }, [stateAssets, groups]);

  const activeAsset = useMemo(() => {
    if (!activeAssetKey || !stateAssets) return null;
    return (
      stateAssets.find((asset) => selectionKey(asset) === activeAssetKey) ??
      null
    );
  }, [activeAssetKey, stateAssets]);

  useEffect(() => {
    if (!activeAssetKey || activeAsset) return;
    setActiveAssetKey(null);
  }, [activeAssetKey, activeAsset, setActiveAssetKey]);

  return {
    owners,
    stateAssets,
    stateFacets,
    groups,
    displayOrder,
    activeAsset,
  };
}
