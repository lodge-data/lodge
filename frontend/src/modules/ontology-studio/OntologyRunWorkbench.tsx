import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { IconChevronDown, IconRefresh, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { formatRelativeAge } from "@/lib/format";
import {
  defineSourceText,
  defineText,
  useI18n,
  type LocalizedText,
} from "@/lib/i18n";
import { statusLabel } from "@/modules/admin/ontologyCompleteness/helpers";

import {
  DataTable,
  EmptyState,
  ErrorNote,
  SectionShell,
  SegmentedTabs,
  StatusChip,
  ToolbarSpacer,
  type Column,
  type StatusTone,
} from "./ui";
import { OntologyRunInspector } from "./OntologyRunInspector";
import {
  buildOntologyRuns,
  isOntologyRunActive,
  ontologyRunKindLabel,
  ontologyRunNeedsAttention,
  type OntologyRunItem,
  type OntologyRunKind,
} from "./ontologyRunModel";

type RunView = "all" | "active" | "attention";

const RUN_VIEWS: ReadonlyArray<{ key: RunView; label: LocalizedText }> = [
  { key: "all", label: defineText("All") },
  { key: "active", label: defineText("Active") },
  { key: "attention", label: defineText("Needs attention") },
];

const RUN_KINDS: ReadonlyArray<{
  value: "" | OntologyRunKind;
  label: LocalizedText;
}> = [
  { value: "", label: defineText("All run types") },
  { value: "extraction", label: defineText("Documents") },
  { value: "materialization", label: defineText("DataTables") },
  { value: "projection", label: defineText("Projection details") },
];

export interface RunSourceFilter {
  assetKind: string;
  assetId: string;
  label: LocalizedText;
}

import { useOntologyRunSources } from "./useOntologyRunSources";

export function OntologyRunWorkbench(props: Parameters<typeof ProjectRunWorkbench>[0]) {
  return <ProjectRunWorkbench key={props.projectId} {...props} />;
}

function ProjectRunWorkbench({
  projectId,
  refreshSignal,
  requestedRunId,
  sourceFilter,
  onClearSource,
  tabsSlot,
}: {
  projectId: string;
  refreshSignal: number;
  requestedRunId: string;
  sourceFilter: RunSourceFilter | null;
  onClearSource: () => void;
  tabsSlot: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  const { sources, nextProjectionCursor, loading, loadingOlder, error,
    reloadNonce, load, loadOlder, onProjectionDetail } = useOntologyRunSources(projectId, refreshSignal);
  const [view, setView] = useState<RunView>("all");
  const [kind, setKind] = useState<"" | OntologyRunKind>("");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  // Closing the inspector must stick. Both auto-select effects below fill an
  // empty selection with the first active run, and the runs list is re-fetched
  // every 3 seconds while anything is active — without this flag the panel
  // reopened one poll after every close. Auto-select stays for arrival cases
  // (first load, a deep-linked requestedRunId, an explicit row click).
  const dismissedRef = useRef(false);
  const runs = useMemo(() => buildOntologyRuns(sources), [sources]);
  const scopedRuns = useMemo(
    () =>
      sourceFilter
        ? runs.filter((run) => run.sourceAssetId === sourceFilter.assetId)
        : runs,
    [runs, sourceFilter],
  );
  const visibleRuns = useMemo(
    () =>
      scopedRuns.filter((run) => {
        if (kind && run.kind !== kind) return false;
        if (view === "active") return isOntologyRunActive(run.status);
        if (view === "attention") return ontologyRunNeedsAttention(run.status);
        return true;
      }),
    [kind, scopedRuns, view],
  );

  useEffect(() => {
    setSelectedKey((current) => {
      if (current && runs.some((run) => run.key === current)) return current;
      const requested = runs.find((run) => run.id === requestedRunId);
      if (requested) {
        dismissedRef.current = false;
        return requested.key;
      }
      if (dismissedRef.current) return current;
      return runs.find((run) => isOntologyRunActive(run.status))?.key ?? null;
    });
  }, [requestedRunId, runs]);

  const hasActiveRun = runs.some((run) => isOntologyRunActive(run.status));
  useEffect(() => {
    if (!hasActiveRun) return;
    const timer = window.setInterval(() => void load({ silent: true }), 3_000);
    return () => window.clearInterval(timer);
  }, [hasActiveRun, load]);

  const selected = runs.find((run) => run.key === selectedKey) ?? null;
  const activeCount = scopedRuns.filter((run) =>
    isOntologyRunActive(run.status),
  ).length;
  const attentionCount = scopedRuns.filter((run) =>
    ontologyRunNeedsAttention(run.status),
  ).length;
  const kindLabel =
    RUN_KINDS.find((option) => option.value === kind)?.label ??
    defineText("All run types");

  useEffect(() => {
    setSelectedKey((current) => {
      if (current && visibleRuns.some((run) => run.key === current))
        return current;
      if (dismissedRef.current) return null;
      return (
        visibleRuns.find((run) => isOntologyRunActive(run.status))?.key ?? null
      );
    });
  }, [visibleRuns]);

  const columns: Array<Column<OntologyRunItem>> = [
    {
      key: "run",
      header: defineSourceText("Run"),
      className: "min-w-64",
      render: (run) => (
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate font-medium">{run.title}</span>
            <span className="shrink-0 text-caption font-medium text-muted-foreground">
              {ontologyRunKindLabel(run.kind)}
            </span>
          </div>
          {run.subtitle ? (
            <div className="truncate text-[11px] text-muted-foreground">
              {run.subtitle}
            </div>
          ) : null}
        </div>
      ),
    },
    {
      key: "status",
      header: defineSourceText("Status"),
      render: (run) => (
        <StatusChip
          tone={runTone(run.status)}
          spinning={run.status === "running"}
        >
          {statusLabel(run.status)}
        </StatusChip>
      ),
    },
    {
      key: "progress",
      header: defineSourceText("Progress"),
      className: "min-w-56",
      render: (run) => <CompactProgress run={run} />,
    },
    {
      key: "started",
      header: defineSourceText("Age"),
      className: "whitespace-nowrap text-muted-foreground",
      render: (run) => formatRelativeAge(run.startedAt),
    },
  ];

  return (
    <SectionShell
      toolbar={
        <>
          {tabsSlot}
          <SegmentedTabs
            tabs={RUN_VIEWS.map((option) => ({
              ...option,
              label: i18nT(option.label),
              count:
                option.key === "active"
                  ? activeCount
                  : option.key === "attention"
                    ? attentionCount
                    : null,
            }))}
            active={view}
            onSelect={setView}
          />
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button size="xs" variant="outline">
                {i18nT(kindLabel)}
                <IconChevronDown className="h-3.5 w-3.5" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              {RUN_KINDS.map((option) => (
                <DropdownMenuItem
                  key={option.value || "all"}
                  onSelect={() => setKind(option.value)}
                >
                  {i18nT(option.label)}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
          {sourceFilter ? (
            <span className="flex min-w-0 max-w-60 items-center gap-1 rounded border border-border bg-muted/40 px-1.5 py-0.5 text-xs text-muted-foreground">
              <span className="truncate">{i18nT(sourceFilter.label)}</span>
              <button
                type="button"
                aria-label={i18nT("Clear source filter")}
                onClick={onClearSource}
                className="rounded p-0.5 hover:bg-accent hover:text-foreground"
              >
                <IconX className="h-3 w-3" />
              </button>
            </span>
          ) : null}
          <ToolbarSpacer />
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                size="icon-xs"
                variant="ghost"
                onClick={() => void load()}
                aria-label={i18nT("Refresh runs")}
              >
                <IconRefresh
                  className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
                />
              </Button>
            </TooltipTrigger>
            <TooltipContent>{i18nT("Refresh runs")}</TooltipContent>
          </Tooltip>
        </>
      }
      inspector={
        selected ? (
          <OntologyRunInspector
            item={selected}
            reloadNonce={reloadNonce}
            onProjectionDetail={onProjectionDetail}
            onChanged={() => void load()}
            onClose={() => {
              dismissedRef.current = true;
              setSelectedKey(null);
            }}
          />
        ) : undefined
      }
    >
      {error ? <ErrorNote message={error} /> : null}
      <DataTable
        columns={columns}
        rows={visibleRuns}
        rowKey={(run) => run.key}
        onRowClick={(run) => {
          dismissedRef.current = false;
          setSelectedKey(run.key);
        }}
        selectedKey={selectedKey}
        loading={loading}
        empty={
          <EmptyState
            title={i18nT("No runs match this view")}
            hint={defineSourceText(
              "Extract entities from documents or DataTables to see runs here.",
            )}
          />
        }
      />
      {nextProjectionCursor ? (
        <div className="flex justify-center p-2">
          <Button
            size="xs"
            variant="ghost"
            disabled={loadingOlder}
            onClick={() => void loadOlder()}
          >
            {loadingOlder ? i18nT("Loading") : i18nT("Load older runs")}
          </Button>
        </div>
      ) : null}
    </SectionShell>
  );
}

function CompactProgress({ run }: { run: OntologyRunItem }) {
  const percent =
    run.progress.fraction === null
      ? null
      : Math.round(run.progress.fraction * 100);
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-center justify-between gap-2 text-[11px]">
        <span className="truncate">{run.progress.label}</span>
        {percent === null ? null : (
          <span className="shrink-0 tabular-nums text-muted-foreground">
            {percent}%
          </span>
        )}
      </div>
      {run.progress.detail ? (
        <div className="truncate text-[11px] tabular-nums text-muted-foreground">
          {run.progress.detail}
        </div>
      ) : null}
      {percent === null ? null : (
        <div className="mt-1 h-1 overflow-hidden rounded-full bg-muted">
          <div
            className="h-full rounded-full bg-primary transition-[width]"
            style={{ width: `${percent}%` }}
          />
        </div>
      )}
    </div>
  );
}

function runTone(status: string): StatusTone {
  if (status === "completed") return "success";
  if (status === "running") return "active";
  if (status === "queued") return "info";
  if (status === "failed" || status === "blocked") return "danger";
  if (status === "stalled" || status === "completed_with_errors")
    return "warning";
  return "neutral";
}
