import { lazy, Suspense } from "react";
import { fileDownloadUrl } from "@/api/browserUrls";
import { ASSET_INFO_LOADING_PROFILES } from "@/components/layout/assetInfoLoadingProfiles";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import {
  AssetInfoLayout,
  AssetInfoSectionSkeleton,
  ErrorView,
  LoadingView,
  PropertiesCard,
  type PropertiesCardField,
} from "@/modules/asset-info/AssetInfoLayout";
import { promotionTarget } from "@/modules/asset-info/filePromotion";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { useCanonicalAssetRoute } from "@/modules/asset-info/useCanonicalAssetRoute";
import { useParams } from "react-router-dom";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

const LazyFileInfoActions = lazy(() =>
  import("@/modules/asset-info/FileInfoActions").then((module) => ({
    default: module.FileInfoActions,
  })),
);
const LazyFilePromoteSection = lazy(() =>
  import("@/modules/asset-info/FilePromoteSection").then((module) => ({
    default: module.FilePromoteSection,
  })),
);

interface FileAssetRead {
  id: string;
  name: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  project_id: string | null;
  extra_metadata: Record<string, unknown> | null;
  has_blob: boolean;
  archived_at: string | null;
  deleted_at: string | null;
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value >= 10 || unitIndex === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[unitIndex]}`;
}

function metadataLabel(
  metadata: Record<string, unknown> | null,
): string | null {
  if (!metadata) return null;
  const source = metadata.source;
  if (typeof source === "string" && source.trim()) {
    return source.replaceAll("_", " ");
  }
  return null;
}

export function FileInfoPage() {
  const { t: i18nT } = useI18n();
  const { projectId, assetId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const state = useAssetFetch<FileAssetRead>(
    projectId && assetId ? `/projects/${projectId}/files/${assetId}` : null,
  );

  useCanonicalAssetRoute(
    "files",
    projectId,
    assetId,
    state.status === "ready" ? state.data.id : undefined,
  );
  if (state.status === "loading") {
    const loadingProfile = ASSET_INFO_LOADING_PROFILES.file;
    return (
      <LoadingView
        label={i18nT(loadingProfile.label)}
        titleWidth={loadingProfile.titleWidth}
        subtitleWidth={loadingProfile.subtitleWidth}
        headerActions="actions"
        actionCount={loadingProfile.actionCount}
        sections={loadingProfile.sections}
      />
    );
  }
  if (state.status === "error")
    return <ErrorView message={i18nT(state.message)} />;

  const file = state.data;
  const promoteTarget = file.has_blob
    ? promotionTarget(file.content_type, file.filename)
    : null;
  const downloadUrl =
    projectId && assetId ? fileDownloadUrl(projectId, assetId) : null;
  const sourceLabel = metadataLabel(file.extra_metadata);
  const fields: PropertiesCardField[] = [
    { label: i18nT("Filename"), value: file.filename, span: true },
    { label: i18nT("Content type"), value: file.content_type, mono: true },
    { label: i18nT("Size"), value: formatBytes(file.size_bytes) },
    {
      label: i18nT("Original bytes"),
      value: file.has_blob ? "Stored" : "Not available",
    },
  ];
  if (sourceLabel) fields.push({ label: i18nT("Source"), value: sourceLabel });
  if (file.archived_at) {
    fields.push({
      label: i18nT("Archived"),
      value: new Date(file.archived_at).toLocaleString(getActiveLocale()),
    });
  }
  if (file.deleted_at) {
    fields.push({
      label: i18nT("Deleted"),
      value: new Date(file.deleted_at).toLocaleString(getActiveLocale()),
    });
  }

  const actions = (
    <LazyFileInfoActions
      assetId={assetId}
      downloadUrl={downloadUrl}
      hasBlob={file.has_blob}
    />
  );

  return (
    <AssetInfoLayout
      kind="file"
      projectId={projectId}
      title={file.name || file.filename}
      subtitle={file.filename}
      actions={actions}
    >
      <PropertiesCard title={i18nT("Details")} fields={fields} />
      {projectId && assetId && promoteTarget ? (
        <Suspense
          fallback={<AssetInfoSectionSkeleton titleWidth="w-20" rows={2} />}
        >
          <LazyFilePromoteSection
            key={`${projectId}:${assetId}`}
            projectId={projectId}
            fileId={assetId}
            contentType={file.content_type}
            filename={file.filename}
            hasBlob={file.has_blob}
          />
        </Suspense>
      ) : null}
      <AssetInfoCommonSections
        projectId={projectId}
        assetKind="file"
        assetId={assetId}
      />
    </AssetInfoLayout>
  );
}
