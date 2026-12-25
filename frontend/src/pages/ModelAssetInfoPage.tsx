import { IconLayoutDashboard } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import {
  AssetInfoLayout,
  AssetInfoSection,
  ErrorView,
  LoadingView,
  PropertiesCard,
} from "@/modules/asset-info/AssetInfoLayout";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import {
  fetchModelCard,
  fetchModelDeployments,
  type ModelAsset,
  type ModelCard,
  type ModelDeployment,
  type ModelRelease,
  type ModelRun,
  type ModelVersion,
} from "@/modules/models/api";
import { ModelCardDocument } from "@/modules/models/ModelCardDocument";
import {
  fetchAvailableHistory,
  type AvailableHistory,
} from "@/modules/models/historyApi";
import { lodgeModelRole } from "@/modules/models/modelRole";
import { modelWorkspaceUrl } from "@/modules/models/modelWorkspaceUrl";

/** Re-ask while some saved history is still being checked against its inputs. */
const PENDING_HISTORY_RETRY_MS = 3000;

interface LifecycleState {
  card: ModelCard | null;
  /** null when the list could not be loaded, so it never reads as empty. */
  runs: ModelRun[] | null;
  versions: ModelVersion[] | null;
  releases: ModelRelease[] | null;
  deployments: ModelDeployment[] | null;
  missingHistory: boolean;
  restrictedHistory: number;
  pendingHistory: number;
}

/** One history list, re-read only while some of its entries are still being checked. */
function useHistory<T>(
  modelId: string | undefined,
  kind: "runs" | "versions" | "releases",
) {
  const [pending, setPending] = useState(false);
  const state = usePolledFetch<AvailableHistory<T>>(
    modelId ? `${modelId}:${kind}` : null,
    async () => {
      const history = await fetchAvailableHistory<T>(modelId ?? "", kind);
      setPending(history.pendingVerification > 0);
      return history;
    },
    pending ? PENDING_HISTORY_RETRY_MS : null,
  );
  return {
    history: state.data,
    failed: state.data === null && state.error !== null,
  };
}

function useLifecycle(modelId: string | undefined): LifecycleState {
  const [card, setCard] = useState<ModelCard | null>(null);
  const [deployments, setDeployments] = useState<ModelDeployment[] | null>([]);
  useEffect(() => {
    if (!modelId) return;
    let cancelled = false;
    void Promise.allSettled([
      fetchModelCard(modelId),
      fetchModelDeployments(modelId),
    ]).then(([cardResult, deploymentResult]) => {
      if (cancelled) return;
      setCard(cardResult.status === "fulfilled" ? cardResult.value : null);
      setDeployments(
        deploymentResult.status === "fulfilled" ? deploymentResult.value : null,
      );
    });
    return () => {
      cancelled = true;
    };
  }, [modelId]);
  const runs = useHistory<ModelRun>(modelId, "runs");
  const versions = useHistory<ModelVersion>(modelId, "versions");
  const releases = useHistory<ModelRelease>(modelId, "releases");
  const histories = [runs, versions, releases];
  const items = <T,>(entry: {
    history: AvailableHistory<T> | null;
    failed: boolean;
  }) => (entry.failed ? null : (entry.history?.items ?? []));
  return {
    card,
    runs: items(runs),
    versions: items(versions),
    releases: items(releases),
    deployments,
    missingHistory: histories.some(
      (entry) => (entry.history?.missingEvidence ?? 0) > 0,
    ),
    restrictedHistory: histories.reduce(
      (sum, entry) => sum + (entry.history?.restricted ?? 0),
      0,
    ),
    pendingHistory: histories.reduce(
      (sum, entry) => sum + (entry.history?.pendingVerification ?? 0),
      0,
    ),
  };
}

function countOrDash<T>(
  rows: T[] | null,
  keep: (row: T) => boolean = () => true,
) {
  return rows === null ? "—" : rows.filter(keep).length;
}

export function ModelAssetInfoPage() {
  const { t: i18nT } = useI18n();
  const { projectId, modelId } = useParams<{
    projectId: string;
    modelId: string;
  }>();
  const modelState = useAssetFetch<ModelAsset>(
    modelId ? `/models/${modelId}` : null,
  );
  const lifecycle = useLifecycle(modelId);
  if (modelState.status === "loading")
    return <LoadingView label={i18nT("Loading model…")} />;
  if (modelState.status === "error")
    return <ErrorView message={i18nT(modelState.message)} />;

  const model = modelState.data;
  const latestVersion = (lifecycle.versions ?? []).toSorted(
    (a, b) => b.version - a.version,
  )[0];
  return (
    <AssetInfoLayout
      kind="model"
      projectId={projectId}
      title={model.name}
      subtitle={model.description}
      actions={
        <Button asChild size="sm">
          <Link
            to={modelWorkspaceUrl(projectId ?? model.project_id, {
              modelId: model.id,
            })}
          >
            <IconLayoutDashboard className="h-4 w-4" />
            {i18nT("Open in Model Workspace")}
          </Link>
        </Button>
      }
    >
      <AssetInfoSection title={i18nT("Model card")}>
        {lifecycle.card ? (
          <ModelCardDocument
            card={lifecycle.card}
            className="h-[42rem] max-h-[70vh] border"
          />
        ) : (
          <p className="text-xs text-muted-foreground">
            {i18nT("No model card has been recorded.")}
          </p>
        )}
      </AssetInfoSection>
      <PropertiesCard
        title={i18nT("Model profile")}
        fields={[
          { label: i18nT("Task"), value: model.task_type },
          { label: i18nT("Target"), value: model.target_column, mono: true },
          {
            label: i18nT("Row key"),
            value: model.entity_key_column ?? "—",
            mono: true,
          },
          { label: i18nT("Configuration"), value: `v${model.config_version}` },
          {
            label: i18nT("Lodge role"),
            value: lodgeModelRole(model) ?? i18nT("Project model"),
          },
          {
            label: i18nT("Development"),
            value: String(model.training_spec.mode ?? "no_code").replace(
              "_",
              "-",
            ),
          },
        ]}
      />
      <PropertiesCard
        title={i18nT("Lifecycle")}
        fields={[
          { label: i18nT("Versions"), value: countOrDash(lifecycle.versions) },
          {
            label: i18nT("Latest version"),
            value: latestVersion
              ? `v${latestVersion.version} · ${latestVersion.state}`
              : "—",
          },
          {
            label: i18nT("Training and evaluation runs"),
            value: countOrDash(lifecycle.runs),
          },
          {
            label: i18nT("Active releases"),
            value: countOrDash(lifecycle.releases, (row) => !row.superseded_at),
          },
          {
            label: i18nT("Ready deployments"),
            value: countOrDash(
              lifecycle.deployments,
              (row) => row.status === "ready",
            ),
          },
        ]}
      />
      {lifecycle.pendingHistory > 0 ? (
        <p role="status" className="text-xs text-muted-foreground">
          {i18nT(
            "Checking {value0} more saved runs and versions against their current input data…",
            { value0: lifecycle.pendingHistory },
          )}
        </p>
      ) : null}
      {lifecycle.missingHistory ? (
        <p role="status" className="text-xs text-muted-foreground">
          {i18nT(
            "Some saved model history is hidden because its original inputs changed after it ran, or it has no access evidence. Its files are preserved. Rerun the work on current data to see new results.",
          )}
        </p>
      ) : null}
      {lifecycle.restrictedHistory > 0 ? (
        <p role="status" className="text-xs text-muted-foreground">
          {i18nT(
            "Saved runs, versions or releases you do not have access to: {value0}. They are not shown here.",
            { value0: lifecycle.restrictedHistory },
          )}
        </p>
      ) : null}
      <AssetInfoSection title={i18nT("Prediction contract")}>
        <SchemaTable
          columns={model.input_schema.columns ?? []}
          empty={i18nT("No input columns registered.")}
        />
      </AssetInfoSection>
      <AssetInfoCommonSections
        projectId={projectId}
        assetKind="model"
        assetId={modelId}
      />
    </AssetInfoLayout>
  );
}

function SchemaTable({
  columns,
  empty,
}: {
  columns: Array<{ name: string; type?: string; dtype?: string }>;
  empty: string;
}) {
  const { t: i18nT } = useI18n();
  if (columns.length === 0)
    return <p className="text-xs text-muted-foreground">{empty}</p>;
  return (
    <table className="w-full text-xs">
      <thead>
        <tr className="border-b text-left text-muted-foreground">
          <th className="px-2 py-1 font-medium">{i18nT("Column")}</th>
          <th className="px-2 py-1 font-medium">{i18nT("Type")}</th>
        </tr>
      </thead>
      <tbody>
        {columns.map((column) => (
          <tr key={column.name} className="border-b">
            <td className="px-2 py-1 font-mono">{column.name}</td>
            <td className="px-2 py-1 text-muted-foreground">
              {column.type ?? column.dtype ?? "—"}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
