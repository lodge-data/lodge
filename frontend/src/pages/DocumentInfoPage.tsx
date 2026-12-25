import { lazy, Suspense, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { browserReadUrl } from "@/api/browserUrls";
import { ASSET_INFO_LOADING_PROFILES } from "@/components/layout/assetInfoLoadingProfiles";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import {
  AssetInfoLayout,
  AssetInfoToolSkeleton,
  ErrorView,
  LoadingView,
  PropertiesCard,
  type PropertiesCardField,
} from "@/modules/asset-info/AssetInfoLayout";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { useCanonicalAssetRoute } from "@/modules/asset-info/useCanonicalAssetRoute";
import { useI18n, getActiveLocale, defineSourceText } from "@/lib/i18n";

const LazyDocumentInfoEvidenceSections = lazy(() =>
  import("@/modules/asset-info/DocumentInfoEvidenceSections").then(
    (module) => ({ default: module.DocumentInfoEvidenceSections }),
  ),
);
const LazyDocumentInfoCitationReader = lazy(() =>
  import("@/modules/asset-info/DocumentInfoCitationReader").then((module) => ({
    default: module.DocumentInfoCitationReader,
  })),
);
const LazyDocumentInfoActions = lazy(() =>
  import("@/modules/asset-info/DocumentInfoActions").then((module) => ({
    default: module.DocumentInfoActions,
  })),
);

interface DocumentRead {
  id: string;
  title: string;
  source_path: string;
  mime_type: string;
  project_id: string | null;
  chunk_count: number;
  processing_status: string;
  kind: string;
  connector_config_id: string | null;
  has_original_blob: boolean;
  deleted_at: string | null;
}

function isSpreadsheetDocument(document: DocumentRead): boolean {
  const mime = document.mime_type.toLowerCase();
  const name = `${document.title} ${document.source_path}`.toLowerCase();
  return (
    mime.includes("spreadsheet") ||
    mime.includes("excel") ||
    mime === "application/vnd.ms-excel" ||
    name.includes(".xlsx") ||
    name.includes(".xls") ||
    name.includes(".ods")
  );
}

function documentSourceLabel(document: DocumentRead): string {
  const title = document.title.trim();
  if (title && title !== document.source_path) return title;
  if (document.source_path.includes(":threads:"))
    return defineSourceText("Gmail thread");
  return document.source_path;
}

function documentConnectorLabel(document: DocumentRead): string {
  const title = document.title.toLowerCase();
  const path = document.source_path.toLowerCase();
  if (title.startsWith("gmail:") || path.includes(":threads:"))
    return defineSourceText("Gmail");
  return defineSourceText("Connector");
}

export function DocumentInfoPage() {
  const { t: i18nT } = useI18n();
  const { projectId, assetId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const navigate = useNavigate();
  const location = useLocation();
  const [openingEditor, setOpeningEditor] = useState(false);
  const [openingWorkbook, setOpeningWorkbook] = useState(false);
  const state = useAssetFetch<DocumentRead>(
    assetId ? `/documents/${assetId}` : null,
  );

  useCanonicalAssetRoute(
    "documents",
    projectId,
    assetId,
    state.status === "ready" ? state.data.id : undefined,
  );
  if (state.status === "loading") {
    const loadingProfile = ASSET_INFO_LOADING_PROFILES.document;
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

  const d = state.data;
  const originalUrl = assetId
    ? browserReadUrl(`/documents/${assetId}/original`)
    : null;
  const canShowOriginalPdf =
    Boolean(originalUrl) &&
    d.has_original_blob &&
    d.mime_type.toLowerCase().includes("pdf");
  const isSpreadsheetSource = isSpreadsheetDocument(d);
  const openEditor = async () => {
    if (!projectId || !assetId || openingEditor) return;
    setOpeningEditor(true);
    try {
      const { openDocumentWorkspaceForSource } =
        await import("@/modules/document-workspaces/api");
      const workspace = await openDocumentWorkspaceForSource(
        projectId,
        assetId,
      );
      navigate(`/projects/${projectId}/document-workspaces/${workspace.id}`);
    } catch (err) {
      void import("@/lib/toastAsync").then(({ showErrorToast }) =>
        showErrorToast(
          err instanceof Error ? err.message : "Failed to open document editor",
        ),
      );
      setOpeningEditor(false);
    }
  };
  const openWorkbook = async () => {
    if (!projectId || !assetId || openingWorkbook) return;
    setOpeningWorkbook(true);
    try {
      const { openSpreadsheetWorkspaceForDocument } =
        await import("@/lib/openSpreadsheetWorkspaceForDocument");
      const route = await openSpreadsheetWorkspaceForDocument({
        projectId,
        documentId: assetId,
        documentTitle: d.title,
      });
      navigate(route);
    } catch (err) {
      void import("@/lib/toastAsync").then(({ showErrorToast }) =>
        showErrorToast(
          err instanceof Error ? err.message : "Failed to open workbook",
        ),
      );
      setOpeningWorkbook(false);
    }
  };

  const detailFields: PropertiesCardField[] = [
    { label: i18nT("MIME type"), value: d.mime_type, mono: true },
    { label: i18nT("Source"), value: documentSourceLabel(d), span: true },
    {
      label: i18nT("Original file"),
      value: d.has_original_blob ? "Stored" : "Not available",
    },
  ];
  if (d.connector_config_id) {
    detailFields.push({
      label: i18nT("Connector"),
      value: documentConnectorLabel(d),
    });
  }
  if (d.deleted_at) {
    detailFields.push({
      label: i18nT("Deleted"),
      value: new Date(d.deleted_at).toLocaleString(getActiveLocale()),
    });
  }

  const actions = (
    <LazyDocumentInfoActions
      projectId={projectId}
      assetId={assetId}
      currentName={d.title}
      originalUrl={originalUrl}
      hasOriginalBlob={d.has_original_blob}
      isSpreadsheetSource={isSpreadsheetSource}
      openingEditor={openingEditor}
      openingWorkbook={openingWorkbook}
      onOpenEditor={() => void openEditor()}
      onOpenWorkbook={() => void openWorkbook()}
      onRenamed={() => state.refetch()}
    />
  );

  return (
    <AssetInfoLayout
      kind="document"
      projectId={projectId}
      title={d.title}
      actions={actions}
    >
      <PropertiesCard
        title={i18nT("Details")}
        fields={detailFields}
        className="col-span-full"
      />
      {canShowOriginalPdf && originalUrl ? (
        <PropertiesCard
          title={i18nT("Original PDF")}
          fields={[]}
          className="col-span-full"
        >
          <div className="-mx-1 overflow-hidden rounded-md border bg-background">
            <iframe
              title={i18nT("{value0} original PDF", { value0: d.title })}
              src={originalUrl}
              className="h-[72vh] min-h-[520px] w-full"
            />
          </div>
        </PropertiesCard>
      ) : null}
      <Suspense fallback={<AssetInfoToolSkeleton rows={5} />}>
        <LazyDocumentInfoEvidenceSections documentId={assetId} />
      </Suspense>
      <AssetInfoCommonSections
        projectId={projectId}
        assetKind="document"
        assetId={assetId}
        compactLineage
      />
      {location.hash ||
      new URLSearchParams(location.search).has("cite-pick") ? (
        <Suspense fallback={null}>
          <LazyDocumentInfoCitationReader
            projectId={projectId}
            documentId={assetId}
          />
        </Suspense>
      ) : null}
    </AssetInfoLayout>
  );
}
