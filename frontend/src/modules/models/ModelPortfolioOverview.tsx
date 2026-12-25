import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { ModelAsset } from "./api";
import { lodgeModelRole, modelUseCase } from "./modelRole";

interface Props {
  projectId: string;
  models: ModelAsset[];
  modelsError?: string;
  computeError?: string;
  servingError?: string;
  onSelect: (modelId: string) => void;
  onCreate: () => void;
}

export function ModelPortfolioOverview({
  projectId,
  models,
  modelsError,
  computeError,
  servingError,
  onSelect,
  onCreate,
}: Props) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex h-full min-h-0 flex-col">
      {(computeError || (servingError && models.some((model) => model.task_type !== "video_events"))) && (
        <div className="border-b px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
          {computeError || servingError}
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-auto p-3">
        {modelsError ? (
          <div className="border border-destructive/40 px-3 py-2 text-xs text-destructive">
            {i18nT("Could not load models")}: {modelsError}
          </div>
        ) : models.length === 0 ? (
          <div className="flex h-full min-h-56 flex-col items-center justify-center border border-dashed text-center">
            <p className="text-sm font-medium">{i18nT("No models yet")}</p>
            <Button className="mt-3" size="sm" onClick={onCreate}>
              {i18nT("New model")}
            </Button>
          </div>
        ) : (
          <table
            className="w-full table-fixed text-left text-xs"
            data-testid="model-portfolio-table"
          >
            <thead className="sticky top-0 bg-background text-muted-foreground">
              <tr className="border-b">
                <th className="w-[28%] px-2 py-1.5 font-medium">
                  {i18nT("Model")}
                </th>
                <th className="w-[22%] px-2 py-1.5 font-medium">
                  {i18nT("Use case")}
                </th>
                <th className="w-[22%] px-2 py-1.5 font-medium">
                  {i18nT("Role")}
                </th>
                <th className="w-[16%] px-2 py-1.5 font-medium">
                  {i18nT("Mode")}
                </th>
                <th className="w-[12%] px-2 py-1.5 font-medium">
                  {i18nT("Info")}
                </th>
              </tr>
            </thead>
            <tbody>
              {models.map((model) => {
                const role = lodgeModelRole(model);
                return (
                  <tr key={model.id} className="border-b hover:bg-surface-hover">
                    <td className="truncate px-2 py-2">
                      <button
                        className="font-medium hover:underline"
                        onClick={() => onSelect(model.id)}
                      >
                        {model.name}
                      </button>
                      {role ? (
                        <span className="block truncate text-caption text-muted-foreground">
                          {role}
                        </span>
                      ) : null}
                    </td>
                    <td className="truncate px-2 py-2">
                      {modelUseCase(model)}
                    </td>
                    <td className="truncate px-2 py-2 text-muted-foreground">
                      {role ?? i18nT("Project prediction model")}
                    </td>
                    <td className="px-2 py-2 capitalize">
                      {model.task_type === "video_events" ? i18nT("Bundle") : String(model.training_spec.mode ?? "no code").replace("_", " ")}
                    </td>
                    <td className="px-2 py-2">
                      <Link
                        className="text-muted-foreground hover:text-foreground hover:underline"
                        to={`/projects/${projectId}/models/${model.id}`}
                      >
                        {i18nT("View")}
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
