import type { AssetKind } from "@/modules/workspace/api";
import { AssetCustomFieldsEditor } from "./AssetCustomFieldsEditor";

interface AssetCustomFieldsSectionProps {
  projectId: string | undefined;
  assetKind: AssetKind;
  assetId: string | undefined;
}

/** Standard bottom-of-info-page wrapper for the custom-fields editor.
 * Hides when no route params have resolved yet (matches the notes
 * section pattern so the two sections stack consistently). */
export function AssetCustomFieldsSection({
  projectId,
  assetKind,
  assetId,
}: AssetCustomFieldsSectionProps) {
  if (!projectId || !assetId) return null;
  return (
    <div className="min-w-0">
      <AssetCustomFieldsEditor
        projectId={projectId}
        assetKind={assetKind}
        assetId={assetId}
      />
    </div>
  );
}
