import type { AssetKind } from "@/modules/workspace/api";
import { AssetNoteEditor } from "./AssetNoteEditor";

interface AssetNoteSectionProps {
  projectId: string | undefined;
  assetKind: AssetKind;
  assetId: string | undefined;
}

/** Standard bottom-of-page wrapper for the asset note editor. Renders
 * nothing when route params haven't resolved yet (avoids the flash of
 * an "error loading note" state with undefined ids). */
export function AssetNoteSection({
  projectId,
  assetKind,
  assetId,
}: AssetNoteSectionProps) {
  if (!projectId || !assetId) return null;
  return (
    <div className="min-w-0">
      <AssetNoteEditor
        projectId={projectId}
        assetKind={assetKind}
        assetId={assetId}
      />
    </div>
  );
}
