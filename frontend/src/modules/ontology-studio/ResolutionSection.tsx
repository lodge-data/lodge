import { useCallback, useEffect, useMemo, useState } from "react";
import { IconLoader2, IconRefresh, IconWorld } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { ResolutionSubTab, StudioSectionProps } from "./api";
import { fetchEntityTypes, isSectionTab } from "./api";
import { ResolutionNameRulesPanel } from "./ResolutionNameRulesPanel";
import { ResolutionPolicyPanel } from "./ResolutionPolicyPanel";
import { ResolutionRunPanel } from "./ResolutionRunPanel";
import { ResolutionSetupDialog } from "./ResolutionSetupDialog";
import { ResolutionTypePicker } from "./ResolutionTypePicker";
import {
  busiestResolutionType,
  withActivityTypes,
  type ResolutionTypeActivity,
} from "./resolutionTypeActivity";
import {
  getResolutionDecisionStats,
  listResolutionContracts,
  type ResolutionContract,
} from "./resolutionWorkbenchApi";
import { SegmentedTabs } from "./ui";
import { useNavSyncedTab } from "./useNavSyncedTab";

type EntityTypeOption = {
  name: string;
  label: string;
  parentType: string | null;
  propertyNames: string[];
};

const RESOLUTION_TABS: ReadonlyArray<{
  key: ResolutionSubTab;
  label: string;
}> = [
  { key: "setup", label: "Setup" },
  { key: "name-rules", label: "Name rules" },
  { key: "runs", label: "Runs" },
  { key: "decisions", label: "Decisions" },
];

// The grouped stats read joins every open decision to its live entities, so a
// queue of tens of thousands is not polled at the run monitor's 5s cadence.
const ACTIVITY_POLL_MS = 30_000;

function isResolutionSubTab(
  value: string | undefined,
): value is ResolutionSubTab {
  return isSectionTab("resolution", value);
}

export function ResolutionSection({
  projectId,
  refreshToken,
  requestRefresh,
  navigatePayload,
}: StudioSectionProps) {
  const [schemaTypes, setSchemaTypes] = useState<EntityTypeOption[]>([]);
  const [entityTypeName, setEntityTypeName] = useState(
    navigatePayload?.entityType ?? "",
  );
  // False until the operator, a deep link, or the busiest-type default picks
  // the type; the alphabetical first type is only a placeholder until then.
  const [typeChosen, setTypeChosen] = useState(
    Boolean(navigatePayload?.entityType),
  );
  const [activity, setActivity] = useState<ResolutionTypeActivity>({
    status: "loading",
  });
  const [contract, setContract] = useState<ResolutionContract | null>(null);
  const [tab, setTab] = useNavSyncedTab(
    navigatePayload?.tab,
    isResolutionSubTab,
    navigatePayload?.runId ? "runs" : "setup",
  );
  const [localRefresh, setLocalRefresh] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [setupDialog, setSetupDialog] = useState<"edit" | "run" | null>(null);
  const [lastPayload, setLastPayload] = useState(navigatePayload);
  if (navigatePayload !== lastPayload) {
    setLastPayload(navigatePayload);
    if (navigatePayload?.entityType) {
      setEntityTypeName(navigatePayload.entityType);
      setTypeChosen(true);
    }
  }
  const entityTypes = useMemo(
    () =>
      withActivityTypes(schemaTypes, activity, (name) => ({
        name,
        label: name,
        parentType: null,
        propertyNames: [],
      })),
    [activity, schemaTypes],
  );
  const busiest =
    !typeChosen && activity.status === "ready" && schemaTypes.length
      ? busiestResolutionType(entityTypes, activity)
      : null;
  if (busiest) {
    setTypeChosen(true);
    setEntityTypeName(busiest);
  } else if (
    // A type that is neither in the schema nor holding queue work (a stale
    // deep link, a deleted type, or the empty placeholder) falls back to the
    // first listed type. Wait for the activity read, since a deprecated type
    // with open decisions is still valid.
    schemaTypes.length &&
    activity.status !== "loading" &&
    !entityTypes.some((option) => option.name === entityTypeName)
  ) {
    setTypeChosen(true);
    setEntityTypeName(entityTypes[0]?.name ?? "");
  }
  // Hold the panels until the default lands, so the first thing shown is the
  // busiest queue rather than an empty one for the alphabetical first type.
  const selectionPending = !typeChosen && activity.status === "loading";
  const effectiveTypeName = selectionPending ? "" : entityTypeName;

  const loadTypes = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const rows = await fetchEntityTypes(projectId, signal);
        const options = rows
          .filter((row) => !row.deprecated_at)
          .map((row) => ({
            name: row.name,
            label: row.display_name || row.name,
            parentType: row.parent_type,
            propertyNames: row.properties
              .map((property) => String(property.name ?? "").trim())
              .filter(Boolean),
          }))
          .sort((left, right) => left.label.localeCompare(right.label));
        options.push({
          name: "*",
          label: "Any object type",
          parentType: null,
          propertyNames: [],
        });
        setSchemaTypes(options);
      } catch (cause) {
        if (!signal?.aborted) {
          setError(cause instanceof Error ? cause.message : String(cause));
        }
      }
    },
    [projectId],
  );

  const loadActivity = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const stats = await getResolutionDecisionStats(projectId, signal);
        if (signal?.aborted) return;
        setActivity({
          status: "ready",
          pendingByType: stats.proposed_by_type,
          activeRunByType: stats.active_runs_by_type,
        });
      } catch (cause) {
        if (!signal?.aborted) {
          const message =
            cause instanceof Error ? cause.message : String(cause);
          // A failed refresh keeps the last good counts rather than dropping
          // the picker's ordering and any deprecated types it made reachable.
          setActivity((current) =>
            current.status === "ready" ? current : { status: "error", message },
          );
        }
      }
    },
    [projectId],
  );

  const loadContract = useCallback(
    async (signal?: AbortSignal) => {
      if (!effectiveTypeName) return;
      setLoading(true);
      setError(null);
      try {
        const rows = await listResolutionContracts(
          projectId,
          effectiveTypeName,
          signal,
        );
        setContract(rows[0] ?? null);
      } catch (cause) {
        if (!signal?.aborted) {
          setError(cause instanceof Error ? cause.message : String(cause));
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [effectiveTypeName, projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadTypes(controller.signal);
    return () => controller.abort();
  }, [loadTypes, refreshToken]);

  useEffect(() => {
    const controller = new AbortController();
    void loadContract(controller.signal);
    return () => controller.abort();
  }, [loadContract, localRefresh, refreshToken]);

  useEffect(() => {
    const controller = new AbortController();
    void loadActivity(controller.signal);
    return () => controller.abort();
  }, [loadActivity, localRefresh, refreshToken]);

  const anyRunActive =
    activity.status === "ready" &&
    Object.keys(activity.activeRunByType).length > 0;
  useEffect(() => {
    if (!anyRunActive) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void loadActivity(controller.signal);
      }
    }, ACTIVITY_POLL_MS);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [anyRunActive, loadActivity]);

  const status = useMemo(() => {
    if (!contract) return "No policy saved";
    if (!contract.enabled) return `Contract v${contract.version} disabled`;
    return `Contract v${contract.version} ready`;
  }, [contract]);
  const entityTypeLabel =
    entityTypes.find((option) => option.name === entityTypeName)?.label ||
    entityTypeName;
  const selectedEntityType = entityTypes.find(
    (option) => option.name === entityTypeName,
  );
  const binaryFormulaSupported =
    !selectedEntityType?.parentType &&
    !entityTypes.some((option) => option.parentType === entityTypeName);

  function refreshAll() {
    setLocalRefresh((value) => value + 1);
    requestRefresh();
  }

  return (
    <div className="@container flex h-full min-h-0 min-w-0 flex-col overflow-hidden">
      <div className="flex h-11 shrink-0 items-center gap-3 border-b border-border px-3">
        <div className="flex min-w-0 items-center gap-2 text-xs">
          <span className="shrink-0 text-muted-foreground">Resolve</span>
          {!entityTypes.length ? (
            <Skeleton className="h-7 w-40" />
          ) : (
            <ResolutionTypePicker
              options={entityTypes}
              value={entityTypeName}
              activity={activity}
              onChange={(name) => {
                setTypeChosen(true);
                setEntityTypeName(name);
              }}
            />
          )}
        </div>
        <div className="flex min-w-0 items-center gap-1.5 border-l border-border pl-3 text-xs">
          <IconWorld className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate font-medium">Entire project</span>
          <span className="hidden truncate text-muted-foreground @[48rem]:inline">
            Every {entityTypeLabel || "selected"} entity, regardless of source
          </span>
        </div>
        <span
          className={`ml-auto shrink-0 text-[11px] ${
            contract?.enabled
              ? "text-emerald-600 dark:text-emerald-400"
              : "text-muted-foreground"
          }`}
        >
          {loading ? "Loading policy…" : status}
        </span>
        <Button
          size="icon"
          variant="ghost"
          className="h-7 w-7 shrink-0"
          aria-label="Refresh Resolution Workbench"
          onClick={refreshAll}
          disabled={loading}
        >
          {loading ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconRefresh className="h-3.5 w-3.5" />
          )}
        </Button>
      </div>

      {error ? (
        <div className="shrink-0 border-b border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      ) : null}

      {selectionPending ? (
        <div
          role="status"
          aria-label="Finding the type with the most decisions"
          className="flex flex-col gap-2 p-3"
        >
          <Skeleton className="h-7 w-72" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      ) : !entityTypeName ? (
        <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
          Create an entity type before configuring resolution.
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex h-10 shrink-0 items-center border-b border-border px-3">
            <SegmentedTabs
              tabs={RESOLUTION_TABS}
              active={tab}
              onSelect={setTab}
            />
          </div>
          <section className="min-h-0 min-w-0 flex-1 overflow-hidden">
            {tab === "setup" ? (
              <ResolutionPolicyPanel
                entityTypeLabel={entityTypeLabel}
                contract={contract}
                onEdit={() => setSetupDialog("edit")}
                onNewRun={() => setSetupDialog("run")}
              />
            ) : null}
            {tab === "name-rules" ? (
              <ResolutionNameRulesPanel
                projectId={projectId}
                entityTypeName={entityTypeName}
                refreshToken={refreshToken + localRefresh}
                onSaved={refreshAll}
              />
            ) : null}
            {tab === "runs" || tab === "decisions" ? (
              <ResolutionRunPanel
                key={`${projectId}:${entityTypeName}`}
                view={tab}
                projectId={projectId}
                entityTypeName={entityTypeName}
                entityTypeLabel={entityTypeLabel}
                contract={contract}
                refreshToken={refreshToken + localRefresh}
                requestedRunId={navigatePayload?.runId}
                activity={activity}
                onRefreshActivity={() => void loadActivity()}
                onChanged={refreshAll}
                onNewRun={() => setSetupDialog("run")}
              />
            ) : null}
          </section>
        </div>
      )}
      <ResolutionSetupDialog
        open={setupDialog !== null}
        mode={setupDialog ?? "edit"}
        projectId={projectId}
        entityTypeName={entityTypeName}
        entityTypeLabel={entityTypeLabel}
        propertyNames={selectedEntityType?.propertyNames ?? []}
        binaryFormulaSupported={binaryFormulaSupported}
        contract={contract}
        onOpenChange={(open) => !open && setSetupDialog(null)}
        onComplete={(saved) => {
          setContract(saved);
          refreshAll();
        }}
      />
    </div>
  );
}
