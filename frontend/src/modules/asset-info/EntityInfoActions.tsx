import { AssetRenameButton } from "@/modules/asset-info/AssetRenameButton";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import { AssetShareButton } from "@/modules/members/AssetShareButton";
import { EntityMergeButton } from "@/modules/asset-info/EntityMergeButton";
import { EntityLinkRecordButton } from "@/modules/asset-info/EntityLinkRecordButton";

interface EntityInfoActionsProps {
  assetId: string | undefined;
  currentName: string;
  currentEntityType: string;
  currentMentionCount: number;
  projectId: string | undefined;
  onMerged: (keeperEntityId: string) => void;
  onRenamed: () => void;
  onLinked: () => void;
}

export function EntityInfoActions({
  assetId,
  currentName,
  currentEntityType,
  currentMentionCount,
  projectId,
  onMerged,
  onRenamed,
  onLinked,
}: EntityInfoActionsProps) {
  return (
    <>
      <EntityLinkRecordButton
        projectId={projectId}
        recordId={assetId}
        recordName={currentName}
        recordType={currentEntityType}
        onLinked={onLinked}
      />
      <EntityMergeButton
        projectId={projectId}
        currentEntityId={assetId}
        currentName={currentName}
        currentEntityType={currentEntityType}
        currentMentionCount={currentMentionCount}
        onMerged={onMerged}
      />
      <AssetRenameButton
        kind="entity"
        assetId={assetId}
        currentName={currentName}
        onRenamed={onRenamed}
      />
      <CitationButton citingAsset={{ kind: "entity", id: assetId }} />
      <BundleExportButton asset={{ kind: "entity", id: assetId }} />
      <AssetShareButton kind="entity" assetId={assetId} />
    </>
  );
}
