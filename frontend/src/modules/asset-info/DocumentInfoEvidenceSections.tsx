import { lazy, Suspense } from "react";
import { DocumentConsentSection } from "@/modules/compliance/DocumentConsentSection";
import { AssetInfoToolSkeleton } from "./AssetInfoSkeletons";

const LazyVersionHistorySection = lazy(() =>
  import("@/modules/versions/VersionHistorySection").then((module) => ({
    default: module.VersionHistorySection,
  })),
);

interface DocumentInfoEvidenceSectionsProps {
  documentId: string | undefined;
}

export function DocumentInfoEvidenceSections({
  documentId,
}: DocumentInfoEvidenceSectionsProps) {
  return (
    <div className="col-span-full grid min-w-0 items-start gap-4 @[64rem]:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="min-w-0">
        <Suspense fallback={<AssetInfoToolSkeleton rows={5} compact />}>
          <LazyVersionHistorySection kind="document" assetId={documentId} />
        </Suspense>
      </div>
      <DocumentConsentSection documentId={documentId} />
    </div>
  );
}
