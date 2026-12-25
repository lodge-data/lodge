import {
  IconAlertTriangle,
  IconColumns3,
  IconList,
  IconPlus,
  IconRefresh,
  IconSearch,
  IconSettings,
  IconTopologyStar3,
} from "@tabler/icons-react";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";
import { OperationsLifecycleGraph } from "./OperationsLifecycleGraph";
import type { LifecycleGraphFocus } from "./operationsLifecycleGraphModel";
import { LifecycleBoard, LifecycleTable } from "./OperationsLifecycleViews";
import type {
  OperationalModel,
  RuntimeObject,
  RuntimeObjectType,
} from "./types";

type ViewMode = "board" | "table";

export function OperationsLifecycleWorkbench({
  viewControl,
  objectTypes,
  objectType,
  objects,
  model,
  modelError,
  modelLoading,
  query,
  selectedObjectId,
  loading,
  truncated,
  onQueryChange,
  onSelect,
  onSelectType,
  onRefresh,
  onOpenModel,
  onCreate,
}: {
  viewControl?: ReactNode;
  objectTypes: RuntimeObjectType[];
  objectType: RuntimeObjectType | null;
  objects: RuntimeObject[];
  model: OperationalModel | null;
  modelError: string | null;
  modelLoading: boolean;
  query: string;
  selectedObjectId: string | null;
  loading: boolean;
  truncated: boolean;
  onQueryChange: (value: string) => void;
  onSelect: (id: string) => void;
  onSelectType: (name: string) => void;
  onRefresh: () => void;
  onOpenModel: () => void;
  onCreate?: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [view, setView] = useState<ViewMode>("board");
  // The board is the work surface; the lifecycle graph is a reference opened
  // on request so it does not push the columns down.
  const [graphOpen, setGraphOpen] = useState(false);
  const [focus, setFocus] = useState<LifecycleGraphFocus | null>(null);
  const hasStates = Boolean(objectType?.states.length);
  const objectTypeName = objectType?.name;

  useEffect(() => {
    if (objectTypeName && !hasStates) setView("table");
    setFocus(null);
  }, [hasStates, objectTypeName]);

  const handleFocus = useCallback((next: LifecycleGraphFocus) => {
    setFocus((current) =>
      current?.kind === next.kind && current.name === next.name ? null : next,
    );
  }, []);
  const focusedObjects = useMemo(
    () =>
      focus?.kind === "action"
        ? objects.filter(
            (object) => object.latest_operation?.operation_name === focus.name,
          )
        : objects,
    [focus, objects],
  );

  return (
    <section className="flex min-h-0 min-w-0 flex-1 flex-col bg-background">
      <header className="flex h-10 shrink-0 items-center gap-2 overflow-x-auto border-b border-border px-2">
        {viewControl}
        {objectTypes.length ? (
          <select
            aria-label={i18nT("Work kinds")}
            value={objectType?.name ?? ""}
            onChange={(event) => onSelectType(event.target.value)}
            className="h-7 w-44 min-w-0 shrink-0 border border-border bg-background px-2 text-xs font-medium"
          >
            {objectTypes.map((type) => (
              <option key={type.name} value={type.name}>
                {type.display_name} ({type.loaded_count})
              </option>
            ))}
          </select>
        ) : loading ? (
          <Skeleton className="h-7 w-44 shrink-0" />
        ) : (
          <Button size="sm" className="h-7 px-2 text-xs" onClick={onOpenModel}>
            <IconPlus size={14} />
            {i18nT("Create a kind")}
          </Button>
        )}
        <label className="relative min-w-28 flex-1">
          <IconSearch className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder={i18nT("Search work items")}
            className="h-7 border-border/70 bg-muted/20 pl-7 text-xs"
          />
        </label>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label={i18nT("See blueprint")}
              onClick={onOpenModel}
            >
              <IconSettings size={14} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{i18nT("See blueprint")}</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label={i18nT("Refresh work items")}
              disabled={loading}
              onClick={onRefresh}
            >
              <IconRefresh
                className={cn("h-3.5 w-3.5", loading && "animate-spin")}
              />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{i18nT("Refresh work items")}</TooltipContent>
        </Tooltip>
        <div className="flex h-7 items-center border border-border">
          <ViewButton
            label="Board"
            active={view === "board"}
            disabled={!hasStates}
            onClick={() => setView("board")}
            icon={<IconColumns3 size={14} />}
          />
          <ViewButton
            label="Table"
            active={view === "table"}
            onClick={() => setView("table")}
            icon={<IconList size={14} />}
          />
        </div>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant={graphOpen ? "secondary" : "ghost"}
              size="icon-xs"
              aria-label={
                graphOpen ? "Hide lifecycle graph" : "Show lifecycle graph"
              }
              aria-pressed={graphOpen}
              onClick={() => setGraphOpen((current) => !current)}
            >
              <IconTopologyStar3 size={14} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>
            {graphOpen ? "Hide lifecycle graph" : "Show lifecycle graph"}
          </TooltipContent>
        </Tooltip>
        <Button
          size="sm"
          className="h-7 shrink-0 px-2 text-xs"
          onClick={onCreate}
          disabled={!onCreate}
        >
          <IconPlus size={14} />
          {i18nT("New work item")}
        </Button>
      </header>

      {graphOpen ? (
        <div
          data-testid="operations-lifecycle-graph"
          aria-busy={modelLoading}
          className="h-56 shrink-0 border-b border-border"
        >
          {modelLoading && !model ? (
            <Skeleton className="h-full w-full rounded-none" />
          ) : modelError ? (
            <div className="flex h-full items-center justify-center px-4 text-center text-xs text-destructive">
              Lifecycle graph unavailable: {modelError}
            </div>
          ) : (
            <OperationsLifecycleGraph
              model={model}
              entityType={objectType?.name ?? null}
              objects={objects}
              focus={focus}
              onFocus={handleFocus}
            />
          )}
        </div>
      ) : null}

      {focus ? (
        <div className="flex h-8 shrink-0 items-center justify-between border-b border-border bg-muted/20 px-3 text-xs">
          <span>
            Focused on {focus.kind === "state" ? "state" : "action"}:{" "}
            <strong>{focusLabel(focus, objectType, model)}</strong>
          </span>
          <button
            type="button"
            className="text-primary hover:underline"
            onClick={() => setFocus(null)}
          >
            Clear
          </button>
        </div>
      ) : null}

      {truncated ? (
        <div className="flex shrink-0 items-center gap-1.5 border-b border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-caption text-amber-700 dark:text-amber-300">
          <IconAlertTriangle size={12} />
          {i18nT("Only the newest loaded work items are shown.")}
        </div>
      ) : null}

      {loading && !objectType ? (
        <div className="min-h-0 flex-1 overflow-hidden">
          <SkeletonRows label={i18nT("Loading…")} density="compact" />
        </div>
      ) : view === "board" && objectType ? (
        <LifecycleBoard
          states={objectType.states}
          objects={focusedObjects}
          model={model}
          objectType={objectType.name}
          selectedObjectId={selectedObjectId}
          focusedState={focus?.kind === "state" ? focus.name : null}
          onSelect={onSelect}
        />
      ) : (
        <LifecycleTable
          objects={focusedObjects}
          selectedObjectId={selectedObjectId}
          onSelect={onSelect}
        />
      )}
    </section>
  );
}

function ViewButton({
  label,
  icon,
  active,
  disabled,
  onClick,
}: {
  label: string;
  icon: React.ReactNode;
  active: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          disabled={disabled}
          aria-label={label}
          aria-pressed={active}
          onClick={onClick}
          className={cn(
            "flex h-full w-7 items-center justify-center disabled:opacity-40",
            active ? "bg-foreground text-background" : "hover:bg-muted",
          )}
        >
          {icon}
        </button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

function focusLabel(
  focus: LifecycleGraphFocus,
  objectType: RuntimeObjectType | null,
  model: OperationalModel | null,
): string {
  if (focus.kind === "state")
    return (
      objectType?.states.find((state) => state.name === focus.name)
        ?.display_name ?? focus.name
    );
  return (
    model?.actions.find((action) => action.name === focus.name)?.display_name ??
    focus.name
  );
}
