import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  IconExternalLink,
  IconLoader2,
  IconPlayerPause,
  IconPlayerPlay,
  IconPlayerStop,
  IconRefresh,
  IconX,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { apiFetch, ApiRequestError } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatNumber, formatRelativeAge, formatUptime } from "@/lib/format";
import { useConfirm } from "@/providers/ConfirmProvider";

import {
  cancelExtractionBatch,
  createExtractionBatch,
  fetchOntologyLiveStatus,
  isExtractionBatchLive,
  pauseExtractionBatch,
  resumeExtractionBatch,
  updateExtractionBatchConfig,
  type CreateExtractionBatchPayload,
  type ExtractionBatchConfigInput,
  type ExtractionBatchConfigUpdate,
  type ExtractionBatchRead,
  type ExtractionScopeKind,
  type OntologyLiveStatus,
} from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import {
  sortCompletenessAssets,
  statusLabel,
} from "@/modules/admin/ontologyCompleteness/helpers";
import type {
  CompletenessAsset,
  CompletenessResponse,
} from "@/modules/admin/ontologyCompleteness/types";
import {
  ENTITY_LIMIT,
  buildEntityListParams,
  propertyFilterParam,
  type AppliedPropertyFilter,
} from "@/modules/admin/ontologyCompleteness/extractionEntitiesQuery";
import type { EntityTypeDefinitionRead } from "@/modules/pipelines/connectorAdminApi";

import {
  isSectionTab,
  type ExtractionSubTab,
  type StudioSectionProps,
} from "./api";
import { ExtractionAccessDenied } from "./ExtractionAccessGate";
import { useNavSyncedTab } from "./useNavSyncedTab";
import { OntologyRunWorkbench } from "./OntologyRunWorkbench";
import { NetworkBuildCounts } from "./NetworkBuildCounts";
import { StartExtractionDialog } from "./StartExtractionDialog";
import { TableExtractionMappingDialog } from "./TableExtractionMappingDialog";
import { AssetInspector } from "./AssetInspector";
import { AssetAnnotationSummary } from "@/modules/workspace/AssetAnnotations";
import { MultiSelectPopover } from "@/components/ui/multi-select-popover";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { SourceContractDialog } from "./SourceContractDialog";
import {
  DataTable,
  EmptyState,
  ErrorNote,
  FieldRow,
  Inspector,
  InspectorSection,
  SectionShell,
  SegmentedTabs,
  SkeletonRows,
  StatusChip,
  ToolbarSearch,
  ToolbarSpacer,
  type Column,
} from "./ui";
import { coverageTone, lifecycleTone, useDebounced } from "./uiHelpers";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";
import type { I18nContextValue, LocalizedText } from "@/lib/i18n";

// ---------------------------------------------------------------------------
// Constants and small mappers

const MAX_CONCURRENCY = 12;
const DEFAULT_CONCURRENCY = 4;
const DEFAULT_CHUNK_SIZE = 6000;

const SUB_TABS: ReadonlyArray<{
  key: ExtractionSubTab;
  label: LocalizedText;
}> = [
  { key: "sources", label: defineText("Sources") },
  { key: "runs", label: defineText("Runs") },
  { key: "entities", label: defineText("Items") },
];

function isExtractionSubTab(
  value: string | undefined,
): value is ExtractionSubTab {
  return isSectionTab("extraction", value);
}

const SCOPE_LABEL: Record<string, LocalizedText> = {
  all: defineText("All documents"),
  stale: defineText("Only stale"),
  never_run: defineText("Only never-run"),
  selected: defineText("Selected documents"),
};

const PROPERTY_FILTER_OPS = [
  { op: "eq", label: "=" },
  { op: "neq", label: "!=" },
  { op: "contains", label: defineText("contains") },
  { op: "in", label: defineText("in") },
  { op: "gt", label: ">" },
  { op: "gte", label: ">=" },
  { op: "lt", label: "<" },
  { op: "lte", label: "<=" },
  { op: "between", label: defineText("between") },
  { op: "exists", label: defineText("exists") },
] as const;

function clampConcurrency(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_CONCURRENCY;
  return Math.min(MAX_CONCURRENCY, Math.max(1, Math.round(value)));
}

function clampChunkSize(value: number): number {
  if (!Number.isFinite(value) || value < 1000) return DEFAULT_CHUNK_SIZE;
  return Math.min(200000, Math.round(value));
}

function propertyFilterLabel(
  filter: AppliedPropertyFilter,
  translate: I18nContextValue["t"],
): string {
  const opLabel =
    PROPERTY_FILTER_OPS.find((entry) => entry.op === filter.op)?.label ??
    filter.op;
  if (filter.op === "exists") {
    return translate("{key} {operator}", {
      key: filter.key,
      operator: translate(opLabel),
    });
  }
  if (filter.op === "between") {
    return translate("{key} {start} to {end}", {
      key: filter.key,
      start: filter.values[0],
      end: filter.values[1],
    });
  }
  return translate("{key} {operator} {values}", {
    key: filter.key,
    operator: translate(opLabel),
    values: filter.values.join(", "),
  });
}

// ---------------------------------------------------------------------------
// Extraction console state: the single active batch plus the cheap live-status
// poll. Inlined here (rather than reused from admin) so the studio owns its own
// job control and does not depend on the retired console components.

interface ExtractionConsole {
  live: OntologyLiveStatus | null;
  batch: ExtractionBatchRead | null;
  error: string | null;
  /** The live-status probe came back 401/403/404: this caller cannot read
   * ontology build internals for this project (no ``ontology.build.read``),
   * as opposed to a real failure. The section shows a plain explanation
   * instead of the tabbed console when this is set. */
  accessDenied: boolean;
  actionPending: boolean;
  /** Increments when a change signal moves (settled queue work, a new run
   * completion, or the batch going terminal) so the heavy tables refetch. */
  heavyToken: number;
  create: (payload: CreateExtractionBatchPayload) => Promise<void>;
  pause: () => Promise<void>;
  resume: () => Promise<void>;
  cancel: () => Promise<void>;
  updateConfig: (payload: ExtractionBatchConfigUpdate) => Promise<void>;
}

function useExtractionConsole(
  projectId: string,
  refreshToken: number,
): ExtractionConsole {
  const [live, setLive] = useState<OntologyLiveStatus | null>(null);
  const [batch, setBatch] = useState<ExtractionBatchRead | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [accessDenied, setAccessDenied] = useState(false);
  const [actionPending, setActionPending] = useState(false);
  const [heavyToken, setHeavyToken] = useState(0);

  const activeIdRef = useRef<string | null>(null);
  activeIdRef.current = batch?.id ?? null;
  const signalRef = useRef<{
    settled: number;
    latestCompletedAt: string | null;
    batchLive: boolean;
  } | null>(null);

  const refresh = useCallback(async () => {
    if (!projectId) return;
    try {
      const status = await fetchOntologyLiveStatus(projectId, {
        includeFunnel: true,
      });
      setLive(status);
      setBatch(status.batch);
      setError(null);
      setAccessDenied(false);
    } catch (err) {
      if (
        err instanceof ApiRequestError &&
        [401, 403, 404].includes(err.status)
      ) {
        setAccessDenied(true);
        setError(null);
        return;
      }
      setAccessDenied(false);
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load file-pulling status"),
      );
    }
  }, [projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh, refreshToken]);

  // Reset the change-signal baseline when the project changes so a stale
  // project's signal never triggers a heavy refetch against the new one.
  useEffect(() => {
    signalRef.current = null;
  }, [projectId]);

  const inFlight =
    (batch !== null && isExtractionBatchLive(batch.status)) ||
    (live?.queue.queued ?? 0) > 0 ||
    (live?.queue.running ?? 0) > 0 ||
    (live?.runs.running ?? 0) > 0;

  useEffect(() => {
    if (!inFlight || !projectId) return;
    let cancelled = false;
    const id = setInterval(() => {
      void (async () => {
        try {
          const status = await fetchOntologyLiveStatus(projectId, {
            includeFunnel: true,
          });
          if (cancelled) return;
          setLive(status);
          // Keep the header batch progressing; adopt the server's batch
          // whenever present so a settled-and-replaced batch still lands.
          if (status.batch) setBatch(status.batch);
          const signal = {
            settled: status.queue.succeeded + status.queue.dead_letter,
            latestCompletedAt: status.runs.latest_completed_at,
            batchLive:
              status.batch !== null &&
              isExtractionBatchLive(status.batch.status),
          };
          const previous = signalRef.current;
          signalRef.current = signal;
          if (!previous) return;
          if (
            previous.settled !== signal.settled ||
            previous.latestCompletedAt !== signal.latestCompletedAt ||
            (previous.batchLive && !signal.batchLive)
          ) {
            setHeavyToken((token) => token + 1);
          }
        } catch {
          // Transient poll failure: keep the last snapshot, retry next tick.
        }
      })();
    }, 5000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [inFlight, projectId]);

  const runAction = useCallback(
    async (action: () => Promise<ExtractionBatchRead>) => {
      setActionPending(true);
      try {
        const next = await action();
        setBatch(next);
      } finally {
        setActionPending(false);
      }
    },
    [],
  );

  const create = useCallback(
    async (payload: CreateExtractionBatchPayload) => {
      await runAction(() => createExtractionBatch(payload));
      setHeavyToken((token) => token + 1);
      void refresh();
    },
    [runAction, refresh],
  );

  const pause = useCallback(async () => {
    if (!batch) return;
    await runAction(() => pauseExtractionBatch(batch.id));
  }, [batch, runAction]);

  const resume = useCallback(async () => {
    if (!batch) return;
    await runAction(() => resumeExtractionBatch(batch.id));
  }, [batch, runAction]);

  const cancel = useCallback(async () => {
    if (!batch) return;
    await runAction(() => cancelExtractionBatch(batch.id));
  }, [batch, runAction]);

  const updateConfig = useCallback(
    async (payload: ExtractionBatchConfigUpdate) => {
      if (!batch) return;
      await runAction(() => updateExtractionBatchConfig(batch.id, payload));
    },
    [batch, runAction],
  );

  return {
    live,
    batch,
    error,
    accessDenied,
    actionPending,
    heavyToken,
    create,
    pause,
    resume,
    cancel,
    updateConfig,
  };
}

// ---------------------------------------------------------------------------
// Section

interface RunSourceFilter {
  assetKind: string;
  assetId: string;
  label: LocalizedText;
}

interface DocumentEntityFilter {
  id: string;
  name: string;
}

export function ExtractionSection(props: StudioSectionProps) {
  const { t: i18nT } = useI18n();
  const { projectId, refreshToken, requestRefresh, navigatePayload } = props;

  const requestedRunId = navigatePayload?.runId ?? "";
  const [tab, setTab] = useNavSyncedTab(
    navigatePayload?.tab,
    isExtractionSubTab,
    requestedRunId ? "runs" : "sources",
  );

  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [runSourceFilter, setRunSourceFilter] =
    useState<RunSourceFilter | null>(
      navigatePayload?.sourceAssetKind && navigatePayload?.sourceAssetId
        ? {
            assetKind: navigatePayload.sourceAssetKind,
            assetId: navigatePayload.sourceAssetId,
            label: navigatePayload.sourceLabel ?? navigatePayload.sourceAssetId,
          }
        : null,
    );
  const [documentEntityFilter, setDocumentEntityFilter] =
    useState<DocumentEntityFilter | null>(null);
  const [mappingTarget, setMappingTarget] = useState<{
    asset: CompletenessAsset;
    startNew: boolean;
  } | null>(null);
  const [contractTarget, setContractTarget] =
    useState<CompletenessAsset | null>(null);

  const console_ = useExtractionConsole(projectId, refreshToken);

  // Follow inbound navigate requests during render (React's sanctioned
  // alternative to a setState-in-effect sync). A source-asset payload focuses
  // the Runs tab on that asset; a bare runId lands on the runs list.
  const [lastPayload, setLastPayload] = useState(navigatePayload);
  if (navigatePayload !== lastPayload) {
    setLastPayload(navigatePayload);
    if (
      navigatePayload?.sourceAssetKind &&
      navigatePayload?.sourceAssetId &&
      navigatePayload.tab === "runs"
    ) {
      setRunSourceFilter({
        assetKind: navigatePayload.sourceAssetKind,
        assetId: navigatePayload.sourceAssetId,
        label: navigatePayload.sourceLabel ?? navigatePayload.sourceAssetId,
      });
      setTab("runs");
    }
    if (navigatePayload?.runId && !isExtractionSubTab(navigatePayload?.tab)) {
      setTab("runs");
    }
  }

  useEffect(() => {
    if (navigatePayload?.tab !== "sources" || !navigatePayload.sourceAssetId) {
      return;
    }
    const controller = new AbortController();
    void (async () => {
      try {
        const params = new URLSearchParams({ project_id: projectId });
        const response = await apiFetch<CompletenessResponse>(
          `/admin/ontology/completeness?${params}`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const target = response.assets.find(
          (asset) =>
            asset.asset_id === navigatePayload.sourceAssetId &&
            (!navigatePayload.sourceAssetKind ||
              asset.asset_kind === navigatePayload.sourceAssetKind),
        );
        if (!target) return;
        if (navigatePayload.mappingId && target.asset_kind === "datatable") {
          setMappingTarget({ asset: target, startNew: true });
        } else {
          setContractTarget(target);
        }
      } catch (cause) {
        if (!controller.signal.aborted) {
          toast.error(
            cause instanceof Error
              ? cause.message
              : "Failed to open the source configuration",
          );
        }
      }
    })();
    return () => controller.abort();
  }, [navigatePayload, projectId]);

  // Reset per-project selection and filters when the active project changes.
  // A render-time sync (React's sanctioned alternative to a setState-in-effect)
  // keeps the inbound navigate payload, applied in the initializers above,
  // intact on first mount because lastProjectId starts equal to projectId.
  const [lastProjectId, setLastProjectId] = useState(projectId);
  if (projectId !== lastProjectId) {
    setLastProjectId(projectId);
    setSelectedDocumentIds([]);
    setRunSourceFilter(null);
    setDocumentEntityFilter(null);
  }

  const handleViewEntities = useCallback(
    (filter: DocumentEntityFilter) => {
      setDocumentEntityFilter(filter);
      setTab("entities");
    },
    [setTab],
  );

  const handleViewRuns = useCallback(
    (asset: CompletenessAsset) => {
      setRunSourceFilter({
        assetKind: asset.asset_kind,
        assetId: asset.asset_id,
        label: asset.name,
      });
      setTab("runs");
    },
    [setTab],
  );

  // Heavy tables refetch on the shell's refreshToken and on every internal
  // change signal.
  const dataToken = refreshToken + console_.heavyToken;

  const tabsSlot = (
    <SegmentedTabs
      tabs={SUB_TABS.map((item) => ({ ...item, label: i18nT(item.label) }))}
      active={tab}
      onSelect={setTab}
    />
  );

  if (console_.accessDenied) {
    return <ExtractionAccessDenied />;
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <JobControlHeader
        projectId={projectId}
        console_={console_}
        selectedDocumentIds={selectedDocumentIds}
        onSelectedConsumed={() => setSelectedDocumentIds([])}
        onConfigureDataTable={(asset) =>
          setMappingTarget({ asset, startNew: true })
        }
      />

      <div className="min-h-0 flex-1">
        {tab === "sources" ? (
          <AssetsTab
            key={`assets-${projectId}`}
            projectId={projectId}
            refreshSignal={dataToken}
            tabsSlot={tabsSlot}
            selectedIds={selectedDocumentIds}
            onSelectionChange={setSelectedDocumentIds}
            onViewEntities={handleViewEntities}
            onViewRuns={handleViewRuns}
            onConfigureContract={setContractTarget}
            onManageMappings={(asset, startNew) =>
              setMappingTarget({ asset, startNew })
            }
            onRefresh={requestRefresh}
          />
        ) : null}
        {tab === "runs" ? (
          <OntologyRunWorkbench
            key={`runs-${projectId}`}
            projectId={projectId}
            refreshSignal={dataToken}
            requestedRunId={requestedRunId}
            sourceFilter={runSourceFilter}
            onClearSource={() => setRunSourceFilter(null)}
            tabsSlot={tabsSlot}
          />
        ) : null}
        {tab === "entities" ? (
          <EntitiesTab
            key={`entities-${projectId}`}
            projectId={projectId}
            refreshSignal={dataToken}
            documentFilter={documentEntityFilter}
            onClearDocumentFilter={() => setDocumentEntityFilter(null)}
            tabsSlot={tabsSlot}
          />
        ) : null}
      </div>
      <TableExtractionMappingDialog
        projectId={projectId}
        target={mappingTarget?.asset ?? null}
        startNew={mappingTarget?.startNew}
        onClose={() => {
          // Materialize and repair run inside the panel, so statuses move.
          setMappingTarget(null);
          requestRefresh();
        }}
        onActivated={() => {
          setMappingTarget(null);
          requestRefresh();
        }}
      />
      <SourceContractDialog
        projectId={projectId}
        target={contractTarget}
        onClose={() => setContractTarget(null)}
        onSaved={requestRefresh}
        onConfigureMatching={(entityType) => props.onNavigate("resolution", { tab: "setup", entityType })}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Job control header

function JobControlHeader({
  projectId,
  console_,
  selectedDocumentIds,
  onSelectedConsumed,
  onConfigureDataTable,
}: {
  projectId: string;
  console_: ExtractionConsole;
  selectedDocumentIds: string[];
  onSelectedConsumed: () => void;
  onConfigureDataTable: (table: CompletenessAsset) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const { live, batch } = console_;
  const isLive = batch !== null && isExtractionBatchLive(batch.status);
  const selectedCount = selectedDocumentIds.length;

  // Knobs for the next batch (seeded once per project from the last batch's
  // config, else the documented defaults).
  const [concurrency, setConcurrency] = useState(DEFAULT_CONCURRENCY);
  const [chunkSize, setChunkSize] = useState(DEFAULT_CHUNK_SIZE);
  const [rateStop, setRateStop] = useState("");
  const [projectRelationships, setProjectRelationships] = useState(true);

  // Seed the next-batch knobs from the most recent batch's config (once per
  // project), else the documented defaults. Render-time syncs (React's
  // sanctioned alternative to a setState-in-effect): the project-change block
  // resets to defaults, then the seed block overrides from the batch config
  // once it arrives.
  const defaultConfig = batch?.config ?? null;
  const [knobProjectId, setKnobProjectId] = useState(projectId);
  const [seededProject, setSeededProject] = useState<string | null>(null);
  if (projectId !== knobProjectId) {
    setKnobProjectId(projectId);
    setSeededProject(null);
    setConcurrency(DEFAULT_CONCURRENCY);
    setChunkSize(DEFAULT_CHUNK_SIZE);
    setRateStop("");
    setProjectRelationships(true);
  }
  if (defaultConfig && seededProject !== projectId) {
    setSeededProject(projectId);
    // Older persisted batches may have an empty config object. Keep the
    // controls defined and fall back to the documented defaults instead of
    // turning controlled inputs into uncontrolled inputs while loading them.
    setConcurrency(clampConcurrency(defaultConfig.concurrency));
    setChunkSize(clampChunkSize(defaultConfig.chunk_size_tokens));
    setRateStop(
      defaultConfig.rate_limit_stop > 0
        ? String(defaultConfig.rate_limit_stop)
        : "",
    );
    setProjectRelationships(defaultConfig.project_relationships ?? true);
  }

  const startBatch = async (scope: ExtractionScopeKind) => {
    const trimmed = rateStop.trim();
    const parsedRate = trimmed === "" ? undefined : Number(trimmed);
    const config: ExtractionBatchConfigInput = {
      concurrency: clampConcurrency(concurrency),
      chunk_size_tokens: clampChunkSize(chunkSize),
      rate_limit_stop:
        parsedRate != null && Number.isFinite(parsedRate) && parsedRate >= 0
          ? parsedRate
          : undefined,
      project_relationships: projectRelationships,
    };
    try {
      await console_.create({
        project_id: projectId,
        scope_kind: scope,
        document_ids: scope === "selected" ? selectedDocumentIds : undefined,
        config,
      });
      if (scope === "selected") onSelectedConsumed();
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to start pulling from files"),
      );
    }
  };

  const handleCancel = async () => {
    const ok = await confirm({
      title: i18nT("Stop pulling from files?"),
      description: i18nT(
        "The runner stops dispatching new documents; in-flight documents finish on their own. You can start a new batch afterward.",
      ),
      confirmLabel: i18nT("Cancel batch"),
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await console_.cancel();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to cancel"),
      );
    }
  };

  const handlePause = async () => {
    try {
      await console_.pause();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to pause"),
      );
    }
  };

  const handleResume = async () => {
    try {
      await console_.resume();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to resume"),
      );
    }
  };

  const done = batch ? batch.succeeded + batch.failed + batch.skipped : 0;
  const pct = batch
    ? Math.round(Math.max(0, Math.min(1, batch.progress)) * 100)
    : 0;
  const canPause = batch?.status === "running" || batch?.status === "queued";
  const canResume = batch?.status === "paused";

  return (
    <div className="shrink-0 border-b border-border">
      <div className="flex flex-wrap items-center gap-2 px-3 py-2">
        {batch ? (
          <StatusChip tone={lifecycleTone(batch.status)} spinning={isLive}>
            {statusLabel(batch.status)}
          </StatusChip>
        ) : (
          <StatusChip tone="neutral">{i18nT("No active batch")}</StatusChip>
        )}
        {batch ? (
          <span className="text-xs text-muted-foreground">
            {i18nT(SCOPE_LABEL[batch.scope_kind] ?? batch.scope_kind)}
            {" · "}
            <span className="tabular-nums">
              {formatNumber(done)}/{formatNumber(batch.total_documents)}
            </span>{" "}
            ({pct}%)
          </span>
        ) : (
          <span className="text-xs text-muted-foreground">
            {i18nT("No files have been pulled yet.")}
          </span>
        )}

        <ToolbarSpacer />

        <NetworkBuildCounts graph={live?.graph} />

        {isLive ? (
          <div className="flex items-center gap-1.5">
            {canPause ? (
              <Button
                size="xs"
                variant="outline"
                onClick={() => void handlePause()}
                disabled={console_.actionPending}
              >
                <IconPlayerPause className="h-3.5 w-3.5" />
                {i18nRich("Pause")}
              </Button>
            ) : null}
            {canResume ? (
              <Button
                size="xs"
                onClick={() => void handleResume()}
                disabled={console_.actionPending}
              >
                <IconPlayerPlay className="h-3.5 w-3.5" />
                {i18nRich("Resume")}
              </Button>
            ) : null}
            <Button
              size="xs"
              variant="outline"
              onClick={() => void handleCancel()}
              disabled={console_.actionPending}
            >
              <IconPlayerStop className="h-3.5 w-3.5" />
              {i18nT("Cancel")}
            </Button>
          </div>
        ) : null}
        <StartExtractionDialog
          projectId={projectId}
          selectedCount={selectedCount}
          selectedDocumentIds={selectedDocumentIds}
          disabled={!projectId || console_.actionPending}
          documentDisabled={isLive}
          onStart={startBatch}
          onConfigureDataTable={onConfigureDataTable}
          concurrency={concurrency}
          chunkSize={chunkSize}
          rateStop={rateStop}
          projectRelationships={projectRelationships}
          onConcurrency={setConcurrency}
          onChunkSize={setChunkSize}
          onRateStop={setRateStop}
          onProjectRelationships={setProjectRelationships}
        />
      </div>

      {console_.error ? <ErrorNote message={console_.error} /> : null}

      {isLive && batch ? (
        <LiveBatchRow
          batch={batch}
          disabled={console_.actionPending}
          onApply={async (payload) => {
            try {
              await console_.updateConfig(payload);
            } catch (err) {
              toast.error(
                err instanceof Error
                  ? err.message
                  : i18nT("Failed to update file-pulling settings"),
              );
            }
          }}
        />
      ) : null}
    </div>
  );
}

function LiveBatchRow({
  batch,
  disabled,
  onApply,
}: {
  batch: ExtractionBatchRead;
  disabled: boolean;
  onApply: (payload: ExtractionBatchConfigUpdate) => Promise<void>;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const pct = Math.round(Math.max(0, Math.min(1, batch.progress)) * 100);
  const tripped =
    batch.config.rate_limit_stop > 0 &&
    batch.rate_limit_hits >= batch.config.rate_limit_stop;

  return (
    <div className="border-t border-border bg-muted/10 px-3 py-2">
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
        <div
          className={`h-full rounded-full transition-[width] duration-500 ${
            batch.status === "failed"
              ? "bg-red-500"
              : batch.status === "completed"
                ? "bg-emerald-500"
                : "bg-blue-500"
          }`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-muted-foreground">
        <span>
          {i18nRich("<tag0> {value0} </tag0> succeeded", {
            value0: formatNumber(batch.succeeded),
            tag0: (chunks) => (
              <span className="font-medium text-emerald-600 dark:text-emerald-400 tabular-nums">
                {chunks}
              </span>
            ),
          })}
        </span>
        <span>
          {i18nRich("<tag0> {value0} </tag0> failed", {
            value0: formatNumber(batch.failed),
            tag0: (chunks) => (
              <span
                className={`tabular-nums font-medium ${batch.failed > 0 ? "text-red-600 dark:text-red-400" : ""}`}
              >
                {chunks}
              </span>
            ),
          })}
        </span>
        <span>
          {i18nRich("<tag0> {value0} </tag0> skipped", {
            value0: formatNumber(batch.skipped),
            tag0: (chunks) => (
              <span className="font-medium tabular-nums">{chunks}</span>
            ),
          })}
        </span>
        <span>
          {i18nRich("<tag0> {value0} </tag0> docs/min", {
            value0: batch.throughput_per_min.toFixed(1),
            tag0: (chunks) => (
              <span className="font-medium tabular-nums">{chunks}</span>
            ),
          })}
        </span>
        {batch.eta_seconds != null ? (
          <span>
            {i18nRich("<tag0> {value0} </tag0> remaining", {
              value0: formatUptime(batch.eta_seconds),
              tag0: (chunks) => <span className="font-medium">{chunks}</span>,
            })}
          </span>
        ) : null}
        {batch.rate_limit_hits > 0 ? (
          <span
            className={
              tripped
                ? "text-red-600 dark:text-red-400"
                : "text-amber-700 dark:text-amber-400"
            }
          >
            {batch.config.rate_limit_stop > 0
              ? i18nT("Breaker {hits}/{limit}{status}", {
                  hits: formatNumber(batch.rate_limit_hits),
                  limit: formatNumber(batch.config.rate_limit_stop),
                  status: tripped ? ` ${i18nT("tripped")}` : "",
                })
              : i18nT("{value0} rate-limit hits", {
                  value0: formatNumber(batch.rate_limit_hits),
                })}
          </span>
        ) : null}
        <ToolbarSpacer />
        <LiveKnobEditor batch={batch} disabled={disabled} onApply={onApply} />
      </div>
      {batch.last_error ? (
        <p className="mt-2 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-700 dark:text-amber-400">
          {batch.last_error}
        </p>
      ) : null}
    </div>
  );
}

/** Mid-run editor for the two live-editable throughput knobs (concurrency and
 * the rate-limit breaker). The runner picks the change up at its next wave. */
function LiveKnobEditor({
  batch,
  disabled,
  onApply,
}: {
  batch: ExtractionBatchRead;
  disabled: boolean;
  onApply: (payload: ExtractionBatchConfigUpdate) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [concurrency, setConcurrency] = useState(
    String(batch.config.concurrency),
  );
  const [rateStop, setRateStop] = useState(
    batch.config.rate_limit_stop > 0
      ? String(batch.config.rate_limit_stop)
      : "",
  );
  const [applying, setApplying] = useState(false);

  // Resync from the server-confirmed values (apply response or another
  // operator's edit arriving via the poll).
  useEffect(() => {
    setConcurrency(String(batch.config.concurrency));
  }, [batch.config.concurrency]);
  useEffect(() => {
    setRateStop(
      batch.config.rate_limit_stop > 0
        ? String(batch.config.rate_limit_stop)
        : "",
    );
  }, [batch.config.rate_limit_stop]);

  const parsedConc = Number(concurrency);
  const concValid =
    Number.isInteger(parsedConc) &&
    parsedConc >= 1 &&
    parsedConc <= MAX_CONCURRENCY;
  const trimmed = rateStop.trim();
  const parsedRate = trimmed === "" ? 0 : Number(trimmed);
  const rateValid =
    trimmed === "" || (Number.isFinite(parsedRate) && parsedRate >= 0);

  const concChanged = concValid && parsedConc !== batch.config.concurrency;
  const rateChanged = rateValid && parsedRate !== batch.config.rate_limit_stop;
  const canApply =
    concValid &&
    rateValid &&
    (concChanged || rateChanged) &&
    !disabled &&
    !applying;

  const apply = async () => {
    setApplying(true);
    try {
      const payload: ExtractionBatchConfigUpdate = {};
      if (concChanged) payload.concurrency = parsedConc;
      if (rateChanged) payload.rate_limit_stop = parsedRate;
      await onApply(payload);
    } finally {
      setApplying(false);
    }
  };

  return (
    <div className="flex items-center gap-1.5">
      <KnobField label={defineSourceText("Concurrency")}>
        <Input
          type="number"
          min={1}
          max={MAX_CONCURRENCY}
          value={concurrency}
          disabled={disabled || applying}
          onChange={(event) => setConcurrency(event.target.value)}
          className="h-6 w-14 px-1.5 text-xs tabular-nums"
        />
      </KnobField>
      <KnobField label={defineSourceText("Rate stop")}>
        <Input
          type="number"
          min={0}
          placeholder={i18nT("Off")}
          value={rateStop}
          disabled={disabled || applying}
          onChange={(event) => setRateStop(event.target.value)}
          className="h-6 w-14 px-1.5 text-xs tabular-nums"
        />
      </KnobField>
      <Button
        size="xs"
        variant="outline"
        onClick={() => void apply()}
        disabled={!canApply}
      >
        {applying ? i18nT("Applying") : i18nT("Apply")}
      </Button>
    </div>
  );
}

function KnobField({
  label,
  children,
}: {
  label: LocalizedText;
  children: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  return (
    <label className="flex items-center gap-1.5 text-label font-medium text-muted-foreground">
      {i18nT(label)}
      {children}
    </label>
  );
}

// ---------------------------------------------------------------------------
// Funnel and JSON display shared by the inspectors

// ---------------------------------------------------------------------------
// Assets tab

function AssetsTab({
  projectId,
  refreshSignal,
  tabsSlot,
  selectedIds,
  onSelectionChange,
  onViewEntities,
  onViewRuns,
  onConfigureContract,
  onManageMappings,
  onRefresh,
}: {
  projectId: string;
  refreshSignal: number;
  tabsSlot: ReactNode;
  selectedIds: string[];
  onSelectionChange: (ids: string[]) => void;
  onViewEntities: (filter: DocumentEntityFilter) => void;
  onViewRuns: (asset: CompletenessAsset) => void;
  onConfigureContract: (asset: CompletenessAsset) => void;
  onManageMappings: (asset: CompletenessAsset, startNew: boolean) => void;
  onRefresh: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [data, setData] = useState<CompletenessResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const loaded = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [tagFilter, setTagFilter] = useState<string[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const debounced = useDebounced(query);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      if (!projectId) return;
      if (!loaded.current) setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ project_id: projectId });
        const response = await apiFetch<CompletenessResponse>(
          `/admin/ontology/completeness?${params}`,
          signal ? { signal } : {},
        );
        if (signal?.aborted) return;
        loaded.current = true;
        setData(response);
      } catch (err) {
        if (signal?.aborted) return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load assets"),
        );
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load, refreshSignal]);

  const assets = useMemo(
    () => sortCompletenessAssets(data?.assets ?? []),
    [data],
  );
  const tagOptions = useMemo(() => {
    const counts = new Map<string, number>();
    for (const asset of assets) {
      for (const tag of asset.tags) {
        counts.set(tag.label, (counts.get(tag.label) ?? 0) + 1);
      }
    }
    return Array.from(counts, ([label, count]) => ({
      value: label,
      label,
      count,
    })).sort((a, b) => a.label.localeCompare(b.label));
  }, [assets]);
  const filtered = useMemo(() => {
    const term = debounced.trim().toLowerCase();
    return assets.filter((asset) => {
      if (
        tagFilter.length > 0 &&
        !asset.tags.some((tag) => tagFilter.includes(tag.label))
      ) {
        return false;
      }
      if (!term) return true;
      return (
        asset.name.toLowerCase().includes(term) ||
        asset.tags.some((tag) => tag.label.toLowerCase().includes(term)) ||
        (asset.note ?? "").toLowerCase().includes(term)
      );
    });
  }, [assets, debounced, tagFilter]);

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const selectedAsset = useMemo(
    () => assets.find((asset) => asset.asset_id === selectedId) ?? null,
    [assets, selectedId],
  );

  const visibleDocumentIds = useMemo(
    () =>
      filtered
        .filter((asset) => asset.asset_kind === "document")
        .map((asset) => asset.asset_id),
    [filtered],
  );
  const allVisibleSelected =
    visibleDocumentIds.length > 0 &&
    visibleDocumentIds.every((id) => selectedSet.has(id));

  const toggle = (assetId: string) => {
    onSelectionChange(
      selectedSet.has(assetId)
        ? selectedIds.filter((id) => id !== assetId)
        : [...selectedIds, assetId],
    );
  };
  const toggleAllVisible = () => {
    onSelectionChange(
      allVisibleSelected
        ? selectedIds.filter((id) => !visibleDocumentIds.includes(id))
        : Array.from(new Set([...selectedIds, ...visibleDocumentIds])),
    );
  };

  const columns: Array<Column<CompletenessAsset>> = [
    {
      key: "select",
      className: "w-8",
      header: (
        <input
          type="checkbox"
          aria-label={i18nT("Select all documents")}
          checked={allVisibleSelected}
          onChange={toggleAllVisible}
        />
      ),
      render: (asset) => {
        const isDocument = asset.asset_kind === "document";
        return (
          <input
            type="checkbox"
            aria-label={i18nT("Select {value0}", { value0: asset.name })}
            checked={selectedSet.has(asset.asset_id)}
            disabled={!isDocument}
            title={
              isDocument
                ? undefined
                : i18nT(
                    "Batch extraction covers documents; this asset materializes through its mapping",
                  )
            }
            onClick={(event) => event.stopPropagation()}
            onChange={() => toggle(asset.asset_id)}
          />
        );
      },
    },
    {
      key: "name",
      header: defineSourceText("Asset"),
      render: (asset) => (
        <span className="flex flex-col gap-1">
          <span className="font-medium">{asset.name}</span>
          <AssetAnnotationSummary
            name={asset.name}
            tags={asset.tags}
            note={asset.note}
          />
        </span>
      ),
    },
    {
      key: "kind",
      header: defineSourceText("Kind"),
      render: (asset) => (
        <Badge variant="secondary">{statusLabel(asset.asset_kind)}</Badge>
      ),
    },
    {
      key: "status",
      header: defineSourceText("Status"),
      render: (asset) => (
        <StatusChip tone={coverageTone(asset.status)}>
          {statusLabel(asset.status)}
        </StatusChip>
      ),
    },
    {
      key: "entities",
      header: defineSourceText("Items"),
      className: "text-right tabular-nums",
      render: (asset) => formatNumber(asset.entity_count),
    },
    {
      key: "rels",
      header: defineSourceText("Links"),
      className: "text-right tabular-nums",
      render: (asset) => formatNumber(asset.relationship_count),
    },
    {
      key: "run",
      header: defineSourceText("Last run"),
      className: "text-muted-foreground",
      render: (asset) =>
        asset.latest_materialized_at
          ? formatRelativeAge(asset.latest_materialized_at)
          : "Never",
    },
  ];

  return (
    <SectionShell
      toolbar={
        <>
          {tabsSlot}
          <ToolbarSpacer />
          {selectedIds.length > 0 ? (
            <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
              {i18nT("{value0} selected", {
                value0: formatNumber(selectedIds.length),
              })}
              <Button
                size="xs"
                variant="ghost"
                onClick={() => onSelectionChange([])}
              >
                {i18nT("Clear")}
              </Button>
            </span>
          ) : null}
          {tagOptions.length > 0 ? (
            <MultiSelectPopover
              options={tagOptions}
              selected={tagFilter}
              onChange={setTagFilter}
              allLabel={defineSourceText("All tags")}
              searchPlaceholder={defineSourceText("Search tags...")}
              emptyMessage={defineSourceText("No tags")}
              triggerClassName="h-7 w-40"
              ariaLabel={defineSourceText("Filter assets by tag")}
            />
          ) : null}
          <ToolbarSearch
            value={query}
            onChange={setQuery}
            placeholder={i18nT("Filter by name, tag, or note")}
          />
          <Button
            size="xs"
            variant="ghost"
            onClick={onRefresh}
            aria-label={i18nT("Refresh assets")}
          >
            <IconRefresh
              className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
            />
          </Button>
        </>
      }
    >
      <Dialog
        open={Boolean(selectedAsset)}
        onOpenChange={(open) => {
          if (!open) setSelectedId(null);
        }}
      >
        {selectedAsset ? (
          <DialogContent
            showCloseButton={false}
            aria-describedby={undefined}
            className="flex max-h-[min(85dvh,48rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl"
          >
            <AssetInspector
              asset={selectedAsset}
              projectId={projectId}
              onAnnotationsChanged={(patch) =>
                setData((current) =>
                  current
                    ? {
                        ...current,
                        assets: current.assets.map((asset) =>
                          asset.asset_id === selectedAsset.asset_id
                            ? { ...asset, ...patch }
                            : asset,
                        ),
                      }
                    : current,
                )
              }
              onViewEntities={(filter) => {
                setSelectedId(null);
                onViewEntities(filter);
              }}
              onViewRuns={(asset) => {
                setSelectedId(null);
                onViewRuns(asset);
              }}
              onManageMappings={(asset, startNew) => {
                setSelectedId(null);
                onManageMappings(asset, startNew);
              }}
              onConfigureContract={(asset) => {
                setSelectedId(null);
                onConfigureContract(asset);
              }}
            />
          </DialogContent>
        ) : null}
      </Dialog>
      {error ? <ErrorNote message={error} /> : null}
      <DataTable
        columns={columns}
        rows={filtered}
        rowKey={(asset) => asset.asset_id}
        onRowClick={(asset) => setSelectedId(asset.asset_id)}
        selectedKey={selectedId}
        loading={loading}
        empty={
          <EmptyState
            title={
              assets.length === 0
                ? i18nT("No files tracked by the Data Map")
                : i18nT("No assets match the filter")
            }
            hint={
              assets.length === 0
                ? defineSourceText(
                    "Add documents or tables to this project, then pull from files.",
                  )
                : undefined
            }
          />
        }
      />
    </SectionShell>
  );
}

// ---------------------------------------------------------------------------
// Entities tab

interface EntityListRow {
  id: string;
  entity_type: string | null;
  canonical_name: string | null;
  aliases: string[];
  mention_count: number;
  source_documents: string[];
}

interface EntitySource {
  document_id: string;
  url: string | null;
  title: string | null;
}

interface EntityRelationshipRow {
  id: string;
  relationship_type: string | null;
  direction?: "incoming" | "outgoing";
  entity_name?: string | null;
  entity_type?: string | null;
}

interface EntityDetail extends EntityListRow {
  context_summary: string | null;
  sources: EntitySource[];
  relationships: EntityRelationshipRow[];
}

function EntitiesTab({
  projectId,
  refreshSignal,
  documentFilter,
  onClearDocumentFilter,
  tabsSlot,
}: {
  projectId: string;
  refreshSignal: number;
  documentFilter: DocumentEntityFilter | null;
  onClearDocumentFilter: () => void;
  tabsSlot: ReactNode;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [entityTypes, setEntityTypes] = useState<EntityTypeDefinitionRead[]>(
    [],
  );
  const [entityType, setEntityType] = useState("");
  const [showAllStrata, setShowAllStrata] = useState(false);
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<EntityListRow[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [propertyFilters, setPropertyFilters] = useState<
    AppliedPropertyFilter[]
  >([]);
  const [draftKey, setDraftKey] = useState("");
  const [draftOp, setDraftOp] = useState("eq");
  const [draftValue, setDraftValue] = useState("");
  const [draftValueHigh, setDraftValueHigh] = useState("");
  const debounced = useDebounced(query);

  const documentFilterId = documentFilter?.id ?? null;

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    void (async () => {
      try {
        const response = await apiFetch<EntityTypeDefinitionRead[]>(
          `/admin/entity-types?project_id=${projectId}&include_deprecated=false`,
          { signal: controller.signal },
        );
        if (!controller.signal.aborted) setEntityTypes(response ?? []);
      } catch {
        // The type dropdown just stays empty; the list still loads.
      }
    })();
    return () => controller.abort();
  }, [projectId, refreshSignal]);

  const propertyKeyOptions = useMemo(() => {
    const names = new Set<string>();
    for (const type of entityTypes) {
      for (const property of type.properties ?? []) {
        const name =
          typeof property.name === "string" ? property.name.trim() : "";
        if (name) names.add(name);
      }
    }
    return Array.from(names).sort((a, b) => a.localeCompare(b));
  }, [entityTypes]);

  const load = useCallback(
    async (signal: AbortSignal) => {
      if (!projectId) return;
      setLoading(true);
      setError(null);
      try {
        const params = buildEntityListParams({
          projectId,
          entityType,
          documentFilterId,
          propertyFilters,
          showAllStrata,
        });
        const response = await apiFetch<EntityListRow[]>(
          `/ontology/entities?${params}`,
          { signal },
        );
        if (signal.aborted) return;
        setRows(response);
        setTruncated(response.length >= ENTITY_LIMIT);
      } catch (err) {
        if (signal.aborted) return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load items"),
        );
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    },
    [projectId, entityType, documentFilterId, propertyFilters, showAllStrata],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load, refreshSignal]);

  const filtered = useMemo(() => {
    const term = debounced.trim().toLowerCase();
    if (!term) return rows;
    return rows.filter((row) => {
      const name = (row.canonical_name ?? "").toLowerCase();
      return (
        name.includes(term) ||
        row.aliases.some((alias) => alias.toLowerCase().includes(term))
      );
    });
  }, [rows, debounced]);

  const addPropertyFilter = () => {
    if (!draftKey) return;
    let values: string[];
    if (draftOp === "exists") {
      values = [];
    } else if (draftOp === "between") {
      if (!draftValue.trim() || !draftValueHigh.trim()) return;
      values = [draftValue.trim(), draftValueHigh.trim()];
    } else if (draftOp === "in") {
      values = draftValue
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean);
      if (values.length === 0) return;
    } else {
      if (!draftValue.trim()) return;
      values = [draftValue.trim()];
    }
    setPropertyFilters((prev) => [
      ...prev,
      { key: draftKey, op: draftOp, values },
    ]);
    setDraftValue("");
    setDraftValueHigh("");
  };

  const columns: Array<Column<EntityListRow>> = [
    {
      key: "name",
      header: defineSourceText("Name"),
      render: (row) => (
        <span className="font-medium">
          {row.canonical_name || i18nT("Unnamed item")}
        </span>
      ),
    },
    {
      key: "type",
      header: defineSourceText("Kind"),
      className: "text-muted-foreground",
      render: (row) => row.entity_type || "—",
    },
    {
      key: "aliases",
      header: defineSourceText("Other names"),
      className: "max-w-64 text-muted-foreground",
      render: (row) =>
        row.aliases.length ? (
          <span className="line-clamp-2">{row.aliases.join(", ")}</span>
        ) : (
          "—"
        ),
    },
    {
      key: "mentions",
      header: defineSourceText("Mentions"),
      className: "text-right tabular-nums",
      render: (row) => formatNumber(row.mention_count),
    },
    {
      key: "docs",
      header: defineSourceText("Docs"),
      className: "text-right tabular-nums",
      render: (row) => formatNumber(row.source_documents.length),
    },
  ];

  return (
    <SectionShell
      toolbar={
        <>
          {tabsSlot}
          <select
            aria-label={i18nT("Kind")}
            className="h-7 rounded-md border border-border bg-background px-2 text-xs"
            value={entityType}
            onChange={(event) => setEntityType(event.target.value)}
          >
            <option value="">{i18nT("All kinds")}</option>
            {entityTypes.map((type) => (
              <option key={type.id} value={type.name}>
                {type.display_name || type.name}
              </option>
            ))}
          </select>
          <label
            className="flex items-center gap-1.5 whitespace-nowrap text-xs text-muted-foreground"
            title={i18nT(
              "Real-world items are shown by default; include work items and other items too.",
            )}
          >
            <input
              type="checkbox"
              className="h-3.5 w-3.5"
              checked={showAllStrata}
              onChange={(event) => setShowAllStrata(event.target.checked)}
            />
            {i18nT("All categories")}
          </label>
          <ToolbarSpacer />
          <ToolbarSearch
            value={query}
            onChange={setQuery}
            placeholder={i18nT("Filter by name or other name")}
          />
        </>
      }
      inspector={
        selectedId ? (
          <EntityInspector
            entityId={selectedId}
            onClose={() => setSelectedId(null)}
          />
        ) : undefined
      }
    >
      <div className="space-y-2 p-3">
        {propertyKeyOptions.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <select
              aria-label={i18nT("Detail")}
              className="h-7 rounded-md border border-border bg-background px-2 text-xs"
              value={draftKey}
              onChange={(event) => setDraftKey(event.target.value)}
            >
              <option value="">{i18nT("Detail")}</option>
              {propertyKeyOptions.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
            <select
              aria-label={i18nT("Detail operator")}
              className="h-7 rounded-md border border-border bg-background px-2 text-xs"
              value={draftOp}
              onChange={(event) => setDraftOp(event.target.value)}
            >
              {PROPERTY_FILTER_OPS.map(({ op, label }) => (
                <option key={op} value={op}>
                  {i18nT(label)}
                </option>
              ))}
            </select>
            {draftOp !== "exists" ? (
              <Input
                aria-label={i18nT("Detail value")}
                className="h-7 w-36 text-xs"
                placeholder={
                  draftOp === "in" ? i18nT("v1, v2") : i18nT("Value")
                }
                value={draftValue}
                onChange={(event) => setDraftValue(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") addPropertyFilter();
                }}
              />
            ) : null}
            {draftOp === "between" ? (
              <Input
                aria-label={i18nT("Detail upper value")}
                className="h-7 w-36 text-xs"
                placeholder={i18nT("Upper value")}
                value={draftValueHigh}
                onChange={(event) => setDraftValueHigh(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") addPropertyFilter();
                }}
              />
            ) : null}
            <Button
              size="xs"
              variant="outline"
              onClick={addPropertyFilter}
              disabled={
                !draftKey ||
                (draftOp !== "exists" && !draftValue.trim()) ||
                (draftOp === "between" && !draftValueHigh.trim())
              }
            >
              {i18nT("Add filter")}
            </Button>
          </div>
        ) : null}

        {propertyFilters.length > 0 ? (
          <div className="flex flex-wrap gap-1">
            {propertyFilters.map((filter, index) => (
              <span
                key={`${propertyFilterParam(filter)}-${index}`}
                className="flex items-center gap-1 rounded border border-border bg-muted/30 px-1.5 py-0.5 text-xs text-muted-foreground"
              >
                {propertyFilterLabel(filter, i18nT)}
                <button
                  type="button"
                  aria-label={i18nT("Remove {value0} filter", {
                    value0: filter.key,
                  })}
                  onClick={() =>
                    setPropertyFilters((prev) =>
                      prev.filter((_, i) => i !== index),
                    )
                  }
                  className="rounded p-0.5 hover:bg-accent hover:text-foreground"
                >
                  <IconX className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        ) : null}

        {documentFilter ? (
          <div className="flex items-center gap-2 rounded border border-border bg-muted/30 px-2 py-1 text-xs text-muted-foreground">
            {i18nRich("Document:<tag0>{value0}</tag0>", {
              value0: documentFilter.name,
              tag0: (chunks) => <span className="font-medium">{chunks}</span>,
            })}
            <Button size="xs" variant="ghost" onClick={onClearDocumentFilter}>
              <IconX className="h-3 w-3" />
              {i18nT("Clear")}
            </Button>
          </div>
        ) : null}

        {truncated ? (
          <p className="text-xs text-muted-foreground">
            {i18nRich(
              "Items shown: {value0}. Narrow the filter to see more.",
              { value0: formatNumber(ENTITY_LIMIT) },
            )}
          </p>
        ) : null}

        {error ? <ErrorNote message={error} /> : null}
      </div>

      {loading && rows.length === 0 ? (
        <SkeletonRows />
      ) : (
        <DataTable
          columns={columns}
          rows={filtered}
          rowKey={(row) => row.id}
          onRowClick={(row) => setSelectedId(row.id)}
          selectedKey={selectedId}
          loading={loading}
          empty={
            <EmptyState
              title={
                rows.length === 0
                  ? i18nT("No items yet")
                  : i18nT("No items match")
              }
              hint={
                rows.length === 0
                  ? defineSourceText("Pull from files to add items.")
                  : undefined
              }
            />
          }
        />
      )}
    </SectionShell>
  );
}

function EntityInspector({
  entityId,
  onClose,
}: {
  entityId: string;
  onClose: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [detail, setDetail] = useState<EntityDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void (async () => {
      try {
        const response = await apiFetch<EntityDetail>(
          `/ontology/entities/${entityId}`,
        );
        if (!cancelled) setDetail(response);
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to load item"),
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [entityId]);

  return (
    <Inspector
      title={detail?.canonical_name || i18nT("Item")}
      subtitle={detail?.entity_type ?? undefined}
      onClose={onClose}
    >
      {loading && !detail ? (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <IconLoader2 className="h-4 w-4 animate-spin" />
          {i18nRich("Loading item…")}
        </p>
      ) : error ? (
        <ErrorNote message={error} />
      ) : detail ? (
        <>
          {detail.context_summary ? (
            <p className="mb-4 text-xs text-muted-foreground">
              {detail.context_summary}
            </p>
          ) : null}

          <InspectorSection label={defineSourceText("Summary")}>
            <FieldRow label={defineSourceText("Mentions")}>
              <span className="tabular-nums">
                {formatNumber(detail.mention_count)}
              </span>
            </FieldRow>
            <FieldRow label={defineSourceText("Links")}>
              <span className="tabular-nums">
                {formatNumber(detail.relationships.length)}
              </span>
            </FieldRow>
            <FieldRow label={defineSourceText("Sources")}>
              <span className="tabular-nums">
                {formatNumber(detail.sources.length)}
              </span>
            </FieldRow>
          </InspectorSection>

          {detail.aliases.length > 0 ? (
            <InspectorSection label={defineSourceText("Other names")}>
              <div className="flex flex-wrap gap-1">
                {detail.aliases.map((alias) => (
                  <Badge key={alias} variant="secondary">
                    {alias}
                  </Badge>
                ))}
              </div>
            </InspectorSection>
          ) : null}

          <InspectorSection label={defineSourceText("Links")}>
            {detail.relationships.length > 0 ? (
              <ul className="space-y-1">
                {detail.relationships.map((rel) => (
                  <li key={rel.id} className="text-xs">
                    <span className="text-muted-foreground">
                      {rel.direction === "incoming" ? "← " : "→ "}
                      {rel.relationship_type || i18nT("related")}
                    </span>{" "}
                    <span className="font-medium">
                      {rel.entity_name || i18nT("unknown")}
                    </span>
                    {rel.entity_type ? (
                      <span className="text-muted-foreground">
                        {" "}
                        ({rel.entity_type})
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-muted-foreground">
                {i18nT("No links.")}
              </p>
            )}
          </InspectorSection>

          <InspectorSection label={defineSourceText("Sources")}>
            {detail.sources.length > 0 ? (
              <ul className="space-y-1">
                {detail.sources.map((source) => (
                  <li key={source.document_id} className="text-xs">
                    {source.url ? (
                      <a
                        href={source.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-primary hover:underline"
                      >
                        <IconExternalLink className="h-3 w-3" />
                        {source.title || source.url}
                      </a>
                    ) : (
                      <span className="text-muted-foreground">
                        {source.title || source.document_id}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-muted-foreground">
                {i18nT("No sources.")}
              </p>
            )}
          </InspectorSection>
        </>
      ) : null}
    </Inspector>
  );
}
