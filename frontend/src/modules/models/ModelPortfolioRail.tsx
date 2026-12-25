import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { IconInfoCircle, IconPlus, IconSearch } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { ModelAsset } from "./api";
import { lodgeModelRole, modelPortfolioGroup, modelUseCase } from "./modelRole";

interface Props {
  projectId: string;
  models: ModelAsset[] | null;
  loadingError?: boolean;
  selectedModelId: string | null;
  query: string;
  onQueryChange: (value: string) => void;
  onSelect: (modelId: string | null) => void;
  onCreate: () => void;
}

export function ModelPortfolioRail({
  projectId,
  models,
  loadingError = false,
  selectedModelId,
  query,
  onQueryChange,
  onSelect,
  onCreate,
}: Props) {
  const { t: i18nT } = useI18n();
  const filtered = (models ?? []).filter((model) => {
    const needle = query.trim().toLowerCase();
    return (
      !needle ||
      `${model.name} ${model.task_type} ${model.target_column ?? ""} ${lodgeModelRole(model) ?? ""} ${modelUseCase(model)}`
        .toLowerCase()
        .includes(needle)
    );
  });
  const groups = (["Lodge defaults", "Project models"] as const)
    .map((label) => ({
      label,
      models: filtered.filter((model) => modelPortfolioGroup(model) === label),
    }))
    .filter((group) => group.models.length > 0);

  return (
    <aside className="flex w-[clamp(11rem,22vw,16rem)] shrink-0 flex-col border-r bg-muted/5">
      <div className="flex h-9 items-center gap-1 border-b px-1.5">
        <button
          type="button"
          onClick={() => onSelect(null)}
          className={cn(
            "min-w-0 flex-1 truncate px-1.5 text-left text-xs font-semibold",
            selectedModelId ? "text-muted-foreground" : "text-foreground",
          )}
        >
          {i18nT("Portfolio")} {models ? `(${models.length})` : ""}
        </button>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              size="icon-sm"
              variant="ghost"
              onClick={onCreate}
              aria-label={i18nT("New model")}
            >
              <IconPlus className="h-3.5 w-3.5" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{i18nT("New model")}</TooltipContent>
        </Tooltip>
      </div>
      <div className="relative border-b p-1.5">
        <IconSearch className="text-muted-foreground pointer-events-none absolute left-3 top-3 h-3.5 w-3.5" />
        <Input
          className="h-7 pl-7 text-xs"
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          placeholder={i18nT("Find models")}
          aria-label={i18nT("Find models")}
        />
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {models === null && !loadingError ? (
          <SkeletonRows label={i18nT("Loading models…")} count={4} />
        ) : null}
        {models && filtered.length === 0 ? (
          <p className="p-3 text-xs text-muted-foreground">
            {query ? i18nT("No matching models.") : i18nT("No models yet.")}
          </p>
        ) : null}
        {groups.map((group) => (
          <section key={group.label}>
            <h3 className="sticky top-0 z-10 border-b bg-background px-2 py-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
              {group.label === "Lodge defaults"
                ? i18nT("Lodge defaults")
                : i18nT("Project models")}
              {" · "}
              {group.models.length}
            </h3>
            {group.models.map((model) => {
              const role = lodgeModelRole(model);
              return (
                <div
                  key={model.id}
                  className={cn(
                    "group flex min-w-0 items-center border-b",
                    selectedModelId === model.id && "bg-accent",
                  )}
                >
                  <button
                    type="button"
                    onClick={() => onSelect(model.id)}
                    className="min-w-0 flex-1 px-2 py-2 text-left"
                  >
                    <span className="block truncate text-xs font-medium">
                      {model.name}
                    </span>
                    <span className="block truncate text-caption text-muted-foreground">
                      {modelUseCase(model)}
                      {role ? ` · ${role}` : ""}
                    </span>
                  </button>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        asChild
                        size="icon-sm"
                        variant="ghost"
                        className="mr-1 opacity-0 focus:opacity-100 group-hover:opacity-100"
                      >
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
                </div>
              );
            })}
          </section>
        ))}
      </div>
    </aside>
  );
}
