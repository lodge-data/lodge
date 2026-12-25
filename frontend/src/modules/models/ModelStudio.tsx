import { IconInfoCircle, IconRefresh } from "@tabler/icons-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { ModelRunKind } from "./api";
import { ModelCreationWorkbench } from "./ModelCreationWorkbench";
import { ModelCardWorkbench } from "./ModelCardWorkbench";
import { ModelStudioSkeleton } from "./ModelStudioSkeleton";
import { ModelDevelopmentWorkbench } from "./ModelDevelopmentWorkbench";
import { ModelEvaluationWorkbench } from "./ModelEvaluationWorkbench";
import { ModelObservabilityWorkbench } from "./ModelObservabilityWorkbench";
import { ModelPortfolioOverview } from "./ModelPortfolioOverview";
import { ModelPortfolioRail } from "./ModelPortfolioRail";
import { ModelDatasetsWorkbench } from "./ModelDatasetsWorkbench";
import { ModelTrackingWorkbench } from "./ModelTrackingWorkbench";
import { ModelRunDialog } from "./ModelRunDialog";
import { ModelRunsTable } from "./ModelRunsTable";
import { ModelRuntimeLibrary } from "./ModelRuntimeLibrary";
import { ModelServingWorkbench } from "./ModelServingWorkbench";
import { ModelVersionsTable } from "./ModelVersionsTable";
import { ModelCodeWorkbench } from "./ModelCodeWorkbench";
import { ModelComputeNotice } from "./ModelComputeNotice";
import { modelComputeGap } from "./modelComputeGap";
import { VideoModelOverview, VideoModelRuns } from "./VideoModelPanels";
import { VideoModelRunDialog } from "./VideoModelRunDialog";
import { VideoModelVersions } from "./VideoModelVersions";
import { SelectedOverview } from "./SelectedOverview";
import { StandardModelCatalog } from "./StandardModelCatalog";
import { useModelStudio } from "./useModelStudio";
import {
  DEFAULT_MODEL_STUDIO_TAB,
  visibleModelStudioTabs,
  blockingModelStudioResources,
  type ModelStudioTab,
} from "./modelStudioTabs";

interface Props {
  projectId: string;
  selectedModelId: string | null;
  creating: boolean;
  /** The folder a new model lands in by default. */
  createFolderId?: string;
  onStartCreate: () => void;
  onCancelCreate: () => void;
  onSelectModel: (modelId: string | null) => void;
  tab: ModelStudioTab;
  onTabChange: (tab: ModelStudioTab) => void;
}

export function ModelStudio({
  projectId,
  selectedModelId,
  creating,
  createFolderId,
  onStartCreate,
  onCancelCreate,
  onSelectModel,
  tab: requestedTab,
  onTabChange,
}: Props) {
  const { t: i18nT } = useI18n();
  const [codeOutputModel, setCodeOutputModel] = useState<string | null>(null);
  const state = useModelStudio(projectId, selectedModelId, requestedTab, selectedModelId !== null && codeOutputModel === selectedModelId);
  const [query, setQuery] = useState("");
  const [runOpen, setRunOpen] = useState(false);
  const [runKind, setRunKind] = useState<"train" | "evaluate">("train");
  const [videoRun, setVideoRun] = useState<{
    kind: ModelRunKind;
    versionId?: string;
  } | null>(null);

  const model = state.selectedModel;
  const videoModel = model?.task_type === "video_events";
  const visibleTabs = visibleModelStudioTabs(model);
  // A saved tab this model does not have (Code on a tabular model) opens on the card instead.
  const tab = visibleTabs.some((item) => item.id === requestedTab)
    ? requestedTab
    : DEFAULT_MODEL_STUDIO_TAB;
  const loadingSelection = blockingModelStudioResources(tab, videoModel).some(
    (resource) => state.loadingResources[resource],
  );
  const requiredRunner =
    model?.training_spec.mode === "code"
      ? "approved_custom"
      : "builtin_tabular";
  const canRun = Boolean(
    state.capacity?.profiles.some((profile) => {
      if (profile.runner_kind !== requiredRunner) return false;
      if (requiredRunner === "builtin_tabular") return true;
      return (
        profile.code_id === model?.training_spec.code_reference &&
        profile.environment_id === model?.training_spec.environment_reference
      );
    }),
  );

  const runnable = videoModel ? Boolean(state.capacity) : canRun;
  const computeLoading = state.loadingResources.compute || Boolean(state.errors.compute);
  const computeGap = computeLoading
    ? null
    : modelComputeGap({
        capacity: state.capacity,
        videoModel: model ? videoModel : null,
        canRun: runnable,
      });
  const showPortfolioGap =
    computeGap !== null &&
    (state.models?.length === 0 || Boolean(state.models?.some((item) => item.task_type === "video_events")));

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="model-studio">
      <header className="flex h-10 shrink-0 items-center gap-2 border-b px-2">
        <div className="min-w-0 flex-1">
          <span className="text-sm font-semibold">{i18nT("Models")}</span>
          {model ? (
            <span className="ml-2 text-xs text-muted-foreground">
              / {model.name}
            </span>
          ) : null}
        </div>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              size="icon-sm"
              variant="ghost"
              onClick={() => void state.refreshAll()}
              aria-label={i18nT("Refresh model studio")}
            >
              <IconRefresh className="h-3.5 w-3.5" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{i18nT("Refresh model studio")}</TooltipContent>
        </Tooltip>
        {model ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button asChild size="icon-sm" variant="ghost">
                <Link
                  to={`/projects/${projectId}/models/${model.id}`}
                  aria-label={i18nT("View model info")}
                >
                  <IconInfoCircle className="h-3.5 w-3.5" />
                </Link>
              </Button>
            </TooltipTrigger>
            <TooltipContent>{i18nT("View model info")}</TooltipContent>
          </Tooltip>
        ) : null}
      </header>
      <div className="flex min-h-0 flex-1">
        <ModelPortfolioRail
          projectId={projectId}
          models={state.models}
          loadingError={Boolean(state.errors.models)}
          selectedModelId={selectedModelId}
          query={query}
          onQueryChange={setQuery}
          onSelect={onSelectModel}
          onCreate={onStartCreate}
        />
        <section className="flex min-w-0 flex-1 flex-col">
          {!model && state.models === null && !state.errors.models ? (
            <ModelStudioSkeleton tab="cards" label={i18nT("Loading models…")} />
          ) : !model ? (
            <>
              <ModelComputeNotice gap={showPortfolioGap ? computeGap : null} />
              <StandardModelCatalog
                projectId={projectId}
                profiles={state.servingCapacity?.profiles ?? []}
                onBound={async (modelId) => {
                  await state.refreshAll();
                  onSelectModel(modelId);
                }}
              />
              <ModelPortfolioOverview
                projectId={projectId}
                models={state.models ?? []}
                modelsError={state.errors.models}
                computeError={state.errors.compute}
                servingError={state.errors.serving}
                onSelect={onSelectModel}
                onCreate={onStartCreate}
              />
            </>
          ) : (
            <>
              <nav
                className="flex h-9 shrink-0 overflow-x-auto border-b px-1"
                aria-label={i18nT("Model studio sections")}
              >
                {visibleTabs.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    aria-current={tab === item.id ? "page" : undefined}
                    onClick={() => onTabChange(item.id)}
                    className={cn(
                      "h-9 shrink-0 border-b-2 px-2.5 text-xs",
                      tab === item.id
                        ? "border-foreground font-medium"
                        : "border-transparent text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {i18nT(item.label)}
                  </button>
                ))}
              </nav>
              <div className="min-h-0 flex-1">
                <ModelComputeNotice gap={computeGap} />
                {state.loadingMoreHistory ? (
                  <p role="status" className="border-b px-3 py-2 text-xs text-muted-foreground">{i18nT("Loading more saved model history…")}</p>
                ) : null}
                {state.pendingVerification > 0 ? (
                  <p
                    role="status"
                    className="border-b px-3 py-2 text-xs text-muted-foreground"
                  >
                    {i18nT(
                      "Checking {value0} more saved runs and versions against their current input data…",
                      { value0: state.pendingVerification },
                    )}
                  </p>
                ) : null}
                {state.missingHistory ? (
                  <p
                    role="status"
                    className="border-b px-3 py-2 text-xs text-muted-foreground"
                  >
                    {i18nT(
                      "Some saved model history is hidden because its original inputs changed after it ran, or it has no access evidence. Its files are preserved. Rerun the work on current data to see new results.",
                    )}
                  </p>
                ) : null}
                {state.restrictedHistory > 0 ? (
                  <p
                    role="status"
                    className="border-b px-3 py-2 text-xs text-muted-foreground"
                  >
                    {i18nT(
                      "Saved runs, versions or releases you do not have access to: {value0}. They are not shown here.",
                      { value0: state.restrictedHistory },
                    )}
                  </p>
                ) : null}
                {Object.entries(state.errors)
                  .filter(
                    ([key, value]) =>
                      ["runs", "versions", "releases"].includes(key) && value,
                  )
                  .map(([key, value]) => (
                    <p
                      key={key}
                      role="alert"
                      className="border-b px-3 py-2 text-xs text-destructive"
                    >
                      {value}
                    </p>
                  ))}
                {loadingSelection ? (
                  <ModelStudioSkeleton tab={tab} label={i18nT("Loading model evidence…")} />
                ) : null}
                {!loadingSelection && tab === "overview" ? (
                  videoModel ? (
                    <VideoModelOverview
                      model={model}
                      versions={state.versions}
                      runs={state.runs}
                    />
                  ) : (
                    <SelectedOverview model={model} state={state} />
                  )
                ) : null}
                {!loadingSelection && tab === "code" && videoModel ? (
                  <ModelCodeWorkbench
                    model={model}
                    capacity={state.capacity}
                    versions={state.versions}
                    runs={state.runs}
                    runsLoading={state.loadingResources.runs}
                    versionsLoading={state.loadingResources.versions}
                    onOpenOutput={() => setCodeOutputModel(model.id)}
                    onVersionBuilt={state.replaceVersion}
                    onRunCreated={state.replaceRun}
                  />
                ) : null}
                {!loadingSelection && tab === "develop" ? (
                  <ModelDevelopmentWorkbench
                    model={model}
                    computeProfiles={state.capacity?.profiles ?? []}
                    onChanged={state.replaceModel}
                    onRun={() => {
                      setRunKind("train");
                      setRunOpen(true);
                    }}
                    canRun={canRun}
                  />
                ) : null}
                {!loadingSelection && tab === "runs" ? (
                  <div className="h-full overflow-auto p-3">
                    {videoModel ? (
                      <VideoModelRuns
                        projectId={projectId}
                        runs={state.runs}
                        canRun={Boolean(state.capacity)}
                        onRun={() => setVideoRun({ kind: "batch_predict" })}
                        onChanged={state.replaceRun}
                      />
                    ) : (
                      <ModelRunsTable
                        projectId={projectId}
                        runs={state.runs}
                        onChanged={state.replaceRun}
                      />
                    )}
                  </div>
                ) : null}
                {!loadingSelection && tab === "tracking" ? (
                  <ModelTrackingWorkbench
                    key={model.id}
                    projectId={projectId}
                    model={model}
                    runs={state.runs}
                    versions={state.versions}
                  />
                ) : null}
                {!loadingSelection && tab === "datasets" ? (
                  <ModelDatasetsWorkbench
                    projectId={projectId}
                    modelId={model.id}
                    runs={state.runs}
                    versions={state.versions}
                  />
                ) : null}
                {!loadingSelection && tab === "evaluate" ? (
                  <ModelEvaluationWorkbench
                    projectId={projectId}
                    versions={state.versions}
                    runs={state.runs}
                    onEvaluate={() => {
                      if (videoModel) setVideoRun({ kind: "evaluate" });
                      else {
                        setRunKind("evaluate");
                        setRunOpen(true);
                      }
                    }}
                    canRun={runnable}
                  />
                ) : null}
                {!loadingSelection && tab === "registry" ? (
                  <div className="h-full overflow-auto p-3">
                    {videoModel ? (
                      <VideoModelVersions
                        projectId={projectId}
                        modelId={model.id}
                        versions={state.versions}
                        runs={state.runs}
                        onVersionChanged={state.replaceVersion}
                        onEvaluate={(version) =>
                          setVideoRun({
                            kind: "evaluate",
                            versionId: version.id,
                          })
                        }
                      />
                    ) : (
                      <ModelVersionsTable
                        modelId={model.id}
                        versions={state.versions}
                        runs={state.runs}
                        releases={state.releases}
                        onVersionChanged={state.replaceVersion}
                        onReleaseCreated={() => void state.refreshSelected()}
                      />
                    )}
                  </div>
                ) : null}
                {!loadingSelection &&
                tab === "runtimes" &&
                state.runtimeCatalog ? (
                  <ModelRuntimeLibrary
                    model={model}
                    catalog={state.runtimeCatalog}
                    onSaved={state.refreshSelected}
                  />
                ) : null}
                {!loadingSelection &&
                tab === "runtimes" &&
                !state.runtimeCatalog ? (
                  <Unavailable
                    message={
                      state.errors.runtimes ||
                      i18nT(
                        "No model runtimes are configured for this project.",
                      )
                    }
                  />
                ) : null}
                {!loadingSelection &&
                tab === "deploy" &&
                state.servingCapacity ? (
                  <div className="h-full overflow-auto p-3">
                    <ModelServingWorkbench
                      model={model}
                      capacity={state.servingCapacity}
                      deployments={state.deployments}
                      releases={state.releases}
                      preferredProfileId={
                        state.runtimeCatalog?.defaults.serving_profile_id
                      }
                      compatibleProfileIds={state.runtimeCatalog?.runtimes
                        .filter(
                          (runtime) =>
                            runtime.workload === "online_inference" &&
                            runtime.compatible,
                        )
                        .map((runtime) => runtime.id)}
                      onChanged={state.replaceDeployment}
                    />
                  </div>
                ) : null}
                {!loadingSelection &&
                tab === "deploy" &&
                !state.servingCapacity ? (
                  <Unavailable
                    message={
                      state.errors.serving ||
                      i18nT("Serving policy is not configured.")
                    }
                  />
                ) : null}
                {!loadingSelection && tab === "cards" ? (
                  <ModelCardWorkbench
                    model={model}
                    versions={state.versions}
                    card={state.card}
                    error={state.errors.card}
                    onRetry={() => void state.refreshSelected()}
                    history={state.cardHistory}
                    historyLoading={state.loadingResources.cardHistory}
                    versionsLoading={state.loadingResources.versions}
                    onChanged={state.replaceCard}
                  />
                ) : null}
                {!loadingSelection && tab === "observability" ? (
                  <ModelObservabilityWorkbench
                    compute={state.capacity}
                    serving={state.servingCapacity}
                    runs={state.runs}
                    deployments={state.deployments}
                    computeError={state.errors.compute}
                    servingError={state.errors.serving}
                  />
                ) : null}
              </div>
            </>
          )}
        </section>
      </div>
      {model && state.capacity && videoModel ? (
        <VideoModelRunDialog
          model={model}
          capacity={state.capacity}
          versions={state.versions}
          open={videoRun !== null}
          onOpenChange={(open) => !open && setVideoRun(null)}
          onCreated={state.replaceRun}
          initialKind={videoRun?.kind}
          initialVersionId={videoRun?.versionId}
        />
      ) : null}
      {model && state.capacity && !videoModel ? (
        <ModelRunDialog
          model={model}
          capacity={state.capacity}
          versions={state.versions}
          open={runOpen}
          onOpenChange={setRunOpen}
          onCreated={state.replaceRun}
          initialKind={runKind}
          preferredProfileId={state.runtimeCatalog?.defaults.compute_profile_id}
        />
      ) : null}
      <ModelCreationWorkbench
        projectId={projectId}
        defaultFolderId={createFolderId}
        open={creating}
        onCancel={onCancelCreate}
        onCreated={(created) => {
          state.replaceModel(created);
          onSelectModel(created.id);
        }}
      />
    </div>
  );
}

function Unavailable({ message }: { message: string }) {
  return (
    <div className="p-3 text-xs text-amber-700 dark:text-amber-300">
      {message}
    </div>
  );
}
