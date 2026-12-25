import { lazy, Suspense, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ASSET_INFO_LOADING_PROFILES } from "@/components/layout/assetInfoLoadingProfiles";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import {
  AssetInfoLayout,
  AssetInfoToolSkeleton,
  LoadingView,
  PropertiesCard,
  type PropertiesCardField,
} from "@/modules/asset-info/AssetInfoLayout";
import { AssetErrorView } from "@/modules/asset-info/AssetErrorView";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { useCanonicalAssetRoute } from "@/modules/asset-info/useCanonicalAssetRoute";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

const LazyDataTableInfoWorkbench = lazy(() =>
  import("@/modules/asset-info/DataTableInfoOperationalSections").then(
    (module) => ({ default: module.DataTableInfoWorkbench }),
  ),
);
const LazyDataTableInfoActions = lazy(() =>
  import("@/modules/asset-info/DataTableInfoActions").then((module) => ({
    default: module.DataTableInfoActions,
  })),
);

interface DataTableRead {
  id: string;
  project_id: string;
  display_name: string;
  columns: DataTableColumnRead[];
  row_count: number | null;
  source_filename: string;
  status: string;
  connector_config_id: string | null;
  source_path: string | null;
  document_id: string | null;
  live_transaction_id?: string | null;
  storage_format?: string;
  iceberg_maintenance?: {
    data_file_count: number;
    snapshot_count: number;
    total_records: number;
    average_records_per_file: number;
    needs_data_file_compaction: boolean;
    needs_snapshot_retention: boolean;
    needs_attention: boolean;
  } | null;
}

interface DataTableColumnRead {
  name: string;
  type?: string;
}

export function DataTableInfoPage() {
  const { t: i18nT } = useI18n();
  const { projectId, assetId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const navigate = useNavigate();
  const [opening, setOpening] = useState(false);
  // Counts are opt-in: without them the API never reports a row total for a
  // governed table, and the page would always say "Not counted".
  const state = useAssetFetch<DataTableRead>(
    assetId ? `/tables/${assetId}?include_counts=true` : null,
  );
  useCanonicalAssetRoute(
    "tables",
    projectId,
    assetId,
    state.status === "ready" ? state.data.id : undefined,
  );
  if (state.status === "loading") {
    const loadingProfile = ASSET_INFO_LOADING_PROFILES.datatable;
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
    return (
      <AssetErrorView
        projectId={projectId}
        kind="datatable"
        assetId={assetId}
        message={i18nT(state.message)}
      />
    );

  const t = state.data;
  const handleOpenInSpreadsheet = async () => {
    if (!projectId || !t) return;
    setOpening(true);
    try {
      const [{ openWorkspaceForDataTable }, spreadsheetApi] = await Promise.all(
        [
          import("@/lib/openWorkspaceForDataTable"),
          import("@/modules/spreadsheet/api"),
        ],
      );
      const route = await openWorkspaceForDataTable({
        projectId,
        datatableId: t.id,
        datatableName: t.display_name,
        list: spreadsheetApi.listSpreadsheetWorkspaces,
        create: spreadsheetApi.createSpreadsheetWorkspace,
        standaloneRoute: (pid, wid) =>
          `/projects/${pid}/workspaces/spreadsheet/${wid}/standalone`,
      });
      if (route) navigate(route);
      else {
        // Viewing as someone, and no spreadsheet of this table exists: the
        // view creates nothing, and this page already shows the table.
        const { toast } = await import("sonner");
        toast.info(
          i18nT(
            "No spreadsheet of this table exists yet, and this view creates nothing.",
          ),
        );
      }
    } catch (err) {
      void import("@/lib/toastAsync").then(({ showErrorToast }) =>
        showErrorToast(
          err instanceof Error
            ? `Failed to open spreadsheet: ${err.message}`
            : "Failed to open spreadsheet",
        ),
      );
    } finally {
      setOpening(false);
    }
  };

  const detailFields: PropertiesCardField[] = [
    {
      label: i18nT("Rows"),
      value:
        t.row_count === null
          ? i18nT("Not counted")
          : t.row_count.toLocaleString(getActiveLocale()),
    },
    {
      label: i18nT("Columns"),
      value: t.columns.length.toLocaleString(getActiveLocale()),
    },
    { label: i18nT("Status"), value: t.status.replaceAll("_", " ") },
  ];
  if (t.source_filename) {
    detailFields.push({
      label: i18nT("Source file"),
      value: t.source_filename,
      mono: true,
    });
  }
  if (t.connector_config_id) {
    detailFields.push({
      label: i18nT("Connector"),
      value: "Connector",
    });
  }
  if (t.storage_format === "iceberg" && t.iceberg_maintenance) {
    const health = t.iceberg_maintenance;
    detailFields.push(
      {
        label: i18nT("Live storage"),
        value: health.needs_attention ? "Maintenance recommended" : "Healthy",
      },
      {
        label: i18nT("Iceberg files"),
        value: health.data_file_count.toLocaleString(getActiveLocale()),
      },
      {
        label: i18nT("Iceberg snapshots"),
        value: health.snapshot_count.toLocaleString(getActiveLocale()),
      },
    );
  }

  const actions = (
    <LazyDataTableInfoActions
      projectId={projectId}
      assetId={assetId}
      currentName={t.display_name}
      openingSpreadsheet={opening}
      onOpenSpreadsheet={() => void handleOpenInSpreadsheet()}
      onRenamed={() => state.refetch()}
    />
  );

  return (
    <AssetInfoLayout
      kind="datatable"
      projectId={projectId}
      title={t.display_name}
      actions={actions}
    >
      <Suspense fallback={<AssetInfoToolSkeleton rows={8} />}>
        <LazyDataTableInfoWorkbench
          projectId={projectId}
          assetId={assetId}
          datatableName={t.display_name}
          onChanged={() => state.refetch()}
          primaryContent={
            <>
              <PropertiesCard title={i18nT("Details")} fields={detailFields} />
              <AssetInfoCommonSections
                projectId={projectId}
                assetKind="datatable"
                assetId={assetId}
                compactLineage
              />
            </>
          }
        />
      </Suspense>
    </AssetInfoLayout>
  );
}
