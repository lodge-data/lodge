import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";

interface TransformInfoActionsProps {
  assetId: string | undefined;
}

export function TransformInfoActions({ assetId }: TransformInfoActionsProps) {
  return (
    <>
      <CitationButton citingAsset={{ kind: "transform", id: assetId }} />
      <BundleExportButton asset={{ kind: "transform", id: assetId }} />
    </>
  );
}
