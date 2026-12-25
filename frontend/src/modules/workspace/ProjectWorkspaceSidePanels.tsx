import { lazy, Suspense } from "react";
import type { AssetDescriptor, TagFacet } from "./api";

const LazyTagFacetSidebar = lazy(() =>
  import("@/modules/workspace/TagFacetSidebar").then((module) => ({
    default: module.TagFacetSidebar,
  })),
);
const LazyAssetInspectorSidebar = lazy(() =>
  import("@/modules/workspace/AssetInspectorSidebar").then((module) => ({
    default: module.AssetInspectorSidebar,
  })),
);

interface ProjectWorkspaceSidePanelsProps {
  projectId: string | undefined;
  tagFacets: TagFacet[];
  selectedTags: string[];
  onToggleTag: (label: string) => void;
  activeAsset: AssetDescriptor | null;
  pinned: boolean;
  onCloseAsset: () => void;
  onOpen: (asset: AssetDescriptor) => void;
  onInfo: (asset: AssetDescriptor) => void;
  onRename?: (asset: AssetDescriptor) => void;
  onDelete?: (asset: AssetDescriptor) => void;
  onArchive?: (asset: AssetDescriptor) => Promise<void> | void;
  onRestore?: (asset: AssetDescriptor) => Promise<void> | void;
  onPin?: (asset: AssetDescriptor) => Promise<void> | void;
  onUnpin?: (asset: AssetDescriptor) => Promise<void> | void;
}

export function ProjectWorkspaceSidePanels({
  projectId,
  tagFacets,
  selectedTags,
  onToggleTag,
  activeAsset,
  pinned,
  onCloseAsset,
  onOpen,
  onInfo,
  onRename,
  onDelete,
  onArchive,
  onRestore,
  onPin,
  onUnpin,
}: ProjectWorkspaceSidePanelsProps) {
  return (
    <>
      {tagFacets.length > 0 ? (
        <Suspense fallback={null}>
          <LazyTagFacetSidebar
            facets={tagFacets}
            selected={selectedTags}
            onToggle={onToggleTag}
          />
        </Suspense>
      ) : null}
      {activeAsset ? (
        <Suspense fallback={null}>
          <LazyAssetInspectorSidebar
            projectId={projectId}
            asset={activeAsset}
            pinned={pinned}
            onClose={onCloseAsset}
            onOpen={onOpen}
            onInfo={onInfo}
            onRename={onRename}
            onDelete={onDelete}
            onArchive={onArchive}
            onRestore={onRestore}
            onPin={onPin}
            onUnpin={onUnpin}
          />
        </Suspense>
      ) : null}
    </>
  );
}
