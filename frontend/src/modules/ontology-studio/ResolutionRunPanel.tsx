import { ResolutionDecisionPaging } from "./ResolutionDecisionPaging";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  IconLoader2,
  IconPlayerPlay,
  IconRefresh,
  IconSquare,
} from "@tabler/icons-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { formatDateTime, formatNumber, useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import type { EntityResolutionDecision, EntityResolutionRun } from "@/modules/admin/entityResolutionTypes";
import { ResolutionPassHistory } from "./ResolutionPassHistory";
import { ResolutionDecisionTable } from "./ResolutionDecisionTable";
import { decisionConfirmation, decisionOutcome } from "./resolutionDecisionCopy";
import { crossProjectTargetId, projectName } from "./crossProjectResolution";
import { useOrganizationProjects } from "@/hooks/useOrganizationProjects";
import {
  cancelResolutionRun,
  decideResolutionCandidate,
  listResolutionDecisions,
  listResolutionRuns,
  repairResolutionCandidate,
  type ResolutionContract,
} from "./resolutionWorkbenchApi";
import {
  ResolutionDecisionDetailDialog,
  type ResolutionDecisionChoice,
} from "./ResolutionDecisionDetailDialog";
import {
  RESOLUTION_STEPS,
  activeResolutionRun,
  resolutionProgressView,
} from "./resolutionRunProgress";
import { ResolutionDecisionToolbar } from "./ResolutionDecisionToolbar";
import type { ResolutionTypeActivity } from "./resolutionTypeActivity";
const POLL_MS = 5_000;

export function ResolutionRunPanel({
  view,
  projectId,
  entityTypeName,
  entityTypeLabel,
  contract,
  refreshToken,
  requestedRunId,
  activity,
  onRefreshActivity,
  onChanged,
  onNewRun,
}: {
  view: "runs" | "decisions";
  projectId: string;
  entityTypeName: string;
  entityTypeLabel: string;
  contract: ResolutionContract | null;
  refreshToken: number;
  requestedRunId?: string;
  /** The section's grouped stats read; the panel shows this type's slice. */
  activity: ResolutionTypeActivity;
  onRefreshActivity: () => void;
  onChanged: () => void;
  onNewRun: () => void;
}) {
  const { locale, t } = useI18n();
  const { projects } = useOrganizationProjects(
    projectId,
    "ontology.data.read",
    view === "decisions",
  );
  const confirm = useConfirm();
  const pending = useRef<AbortController | null>(null);
  const [runs, setRuns] = useState<EntityResolutionRun[]>([]);
  const [decisions, setDecisions] = useState<EntityResolutionDecision[]>([]);
  const [offset, setOffset] = useState(0);
  const [decisionStatus, setDecisionStatus] = useState("proposed");
  const [loading, setLoading] = useState(false);
  const [action, setAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reviewNotice, setReviewNotice] = useState<{ scope: string; text: string } | null>(null);
  const [selectedDecision, setSelectedDecision] = useState<EntityResolutionDecision | null>(null);

  const activeRun = useMemo(() => activeResolutionRun(runs), [runs]);
  const activeProgress = activeRun ? resolutionProgressView(activeRun, Date.now(), locale) : null;
  const activeStageIndex = Number(activeRun?.progress?.stage_index ?? 0);

  const load = useCallback(
    async (silent = false, signal?: AbortSignal) => {
      if (!entityTypeName) return;
      pending.current?.abort();
      const controller = new AbortController();
      pending.current = controller;
      const requestSignal = AbortSignal.any([
        controller.signal,
        AbortSignal.timeout(30_000),
        ...(signal ? [signal] : []),
      ]);
      if (!silent) setLoading(true);
      setError(null);
      try {
        if (view === "runs") {
          const runRows = await listResolutionRuns(
            projectId,
            entityTypeName,
            requestSignal,
          );
          if (!requestSignal.aborted) setRuns(runRows);
        } else {
          const rows = await listResolutionDecisions(
            projectId,
            entityTypeName,
            decisionStatus,
            requestSignal,
            offset,
          );
          if (!requestSignal.aborted) setDecisions(rows);
        }
      } catch (cause) {
        if (!controller.signal.aborted && !signal?.aborted) {
          setError(cause instanceof Error ? cause.message : String(cause));
        }
      } finally {
        if (!controller.signal.aborted && !signal?.aborted && !silent)
          setLoading(false);
      }
    },
    [decisionStatus, entityTypeName, projectId, view, offset],
  );

  useEffect(() => {
    setDecisions([]);
    const controller = new AbortController();
    void load(false, controller.signal);
    return () => {
      controller.abort();
      pending.current?.abort();
    };
  }, [load, refreshToken]);

  useEffect(() => {
    if (!activeRun || view !== "runs") return;
    let stopped = false;
    let timer: number;
    const poll = async () => {
      await load(true);
      if (!stopped) timer = window.setTimeout(poll, POLL_MS);
    };
    timer = window.setTimeout(poll, POLL_MS);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [activeRun, load, view]);

  async function cancel(run: EntityResolutionRun) {
    const approved = await confirm({
      title: `Cancel this ${entityTypeLabel} resolution run?`,
      description:
        "The worker stops at its next checkpoint and unapplied merges remain unchanged.",
      confirmLabel: "Cancel run",
    });
    if (!approved) return;
    setAction(run.id);
    try {
      await cancelResolutionRun(run.id);
      toast.success("Cancellation requested");
      await load(true);
    } catch (cause) {
      toast.error(
        cause instanceof Error ? cause.message : "Failed to cancel run",
      );
    } finally {
      setAction(null);
    }
  }

  async function decide(
    decision: EntityResolutionDecision,
    choice: ResolutionDecisionChoice,
  ) {
    const targetProject = projectName(projects, crossProjectTargetId(decision));
    const approved = await confirm(
      decisionConfirmation(decision, choice, targetProject, t),
    );
    if (!approved) return;
    setAction(decision.id);
    setReviewNotice(null);
    try {
      const result = await decideResolutionCandidate(decision, choice);
      const { saved, notice } = decisionOutcome(result, decision, choice, targetProject, t);
      setReviewNotice(notice ? { scope: `${projectId}/${entityTypeName}`, text: notice } : null);
      toast.success(saved);
      setSelectedDecision(null);
      setDecisions([]);
      onChanged();
      await load(true);
    } catch (cause) {
      setSelectedDecision(null);
      setDecisions([]);
      setError(cause instanceof Error ? cause.message : "Decision failed");
      toast.error(cause instanceof Error ? cause.message : "Decision failed");
    } finally {
      setAction(null);
    }
  }

  async function repair(decision: EntityResolutionDecision) {
    const approved = await confirm({
      title: "Separate these merged entities?",
      description:
        "The active entity graph will be rebuilt without this merge, and the pair will be protected from merging again.",
      confirmLabel: "Repair merge",
    });
    if (!approved) return;
    setAction(decision.id);
    try {
      await repairResolutionCandidate(decision);
      toast.success("Repair queued");
      setSelectedDecision(null);
      onChanged();
      await load(true);
    } catch (cause) {
      toast.error(cause instanceof Error ? cause.message : "Repair failed");
    } finally {
      setAction(null);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-10 shrink-0 items-center gap-2 border-b border-border px-3">
        <div className="min-w-0">
          <p className="truncate text-xs font-medium">
            {view === "runs" ? "Project-wide runs" : "Resolution decisions"}
          </p>
          <p className="truncate text-[10px] text-muted-foreground">
            {view === "runs" ? (
              <>
                Every {entityTypeLabel} entity ·{" "}
                {contract
                  ? `contract v${contract.version}`
                  : "save a setup first"}
              </>
            ) : activity.status === "loading" ? (
              "Counting decisions…"
            ) : activity.status === "error" ? (
              `Review count unavailable: ${activity.message}`
            ) : (
              `${formatNumber(activity.pendingByType[entityTypeName] ?? 0, locale)} need review`
            )}
          </p>
        </div>
        <Button
          size="icon"
          variant="ghost"
          className="ml-auto h-7 w-7"
          aria-label="Refresh resolution monitor"
          onClick={() => {
            void load();
            if (view === "decisions") onRefreshActivity();
          }}
          disabled={loading}
        >
          <IconRefresh
            className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
          />
        </Button>
        {view === "decisions" ? (
          <ResolutionDecisionToolbar
            status={decisionStatus}
            onStatusChange={(status) => {
              setOffset(0);
              setDecisionStatus(status);
            }}
            onNewRun={onNewRun}
          />
        ) : activeRun ? (
          <Button
            size="sm"
            variant="outline"
            className="h-7"
            disabled={
              action === activeRun.id || activeRun.status === "cancelling"
            }
            onClick={() => void cancel(activeRun)}
          >
            <IconSquare className="h-3.5 w-3.5" />
            {activeRun.status === "cancelling" ? "Cancelling" : "Cancel"}
          </Button>
        ) : (
          <Button size="sm" className="h-7" onClick={onNewRun}>
            <IconPlayerPlay className="h-3.5 w-3.5" />
            New resolution run
          </Button>
        )}
      </div>

      {view === "decisions" && reviewNotice?.scope === `${projectId}/${entityTypeName}` ? (
        <p role="status" className="shrink-0 border-b border-border px-3 py-2 text-xs">
          {reviewNotice.text}
        </p>
      ) : null}
      {error ? (
        <div className="border-b border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      ) : null}

      {view === "runs" && activeRun ? (
        <div
          className="shrink-0 border-b border-border px-3 py-2"
          aria-live="polite"
        >
          <div className="flex items-center text-xs">
            <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            <span className="font-medium">{activeProgress?.title}</span>
            <span className="ml-auto text-[11px] tabular-nums text-muted-foreground">
              {activeProgress?.stepLabel}
            </span>
          </div>
          <div className="mt-0.5 flex min-w-0 items-start gap-2 pl-5 text-[11px] text-muted-foreground">
            <span className="min-w-0 flex-1">{activeProgress?.detail}</span>
            {activeProgress?.updatedLabel ? (
              <span className="ml-auto shrink-0 tabular-nums">
                Updated {activeProgress.updatedLabel} ago
              </span>
            ) : null}
          </div>
          <div className="mt-2">
            <ol
              className="grid grid-cols-7 gap-px text-[10px]"
              aria-label="Resolution run steps"
            >
              {RESOLUTION_STEPS.map((step, index) => {
                const current = activeRun.progress?.stage === step.key;
                const complete = activeStageIndex > index + 1;
                return (
                  <li
                    key={step.key}
                    aria-current={current ? "step" : undefined}
                    className={`border-t-2 px-1 pt-1 text-center ${
                      current
                        ? "border-primary font-medium text-foreground"
                        : complete
                          ? "border-primary/50 text-foreground"
                          : "border-muted text-muted-foreground"
                    }`}
                  >
                    <span className="mr-1 tabular-nums">{index + 1}</span>
                    {step.label}
                  </li>
                );
              })}
            </ol>
          </div>
        </div>
      ) : null}

      {view === "runs" ? (
        <div className="min-h-0 flex-1 overflow-auto">
          <ResolutionPassHistory run={activeRun ?? runs[0]} />
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 border-b border-border bg-background text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-1.5 font-medium">Recent runs</th>
                <th className="px-2 py-1.5 font-medium">Status</th>
                <th className="px-2 py-1.5 font-medium">Engine</th>
                <th className="px-3 py-1.5 text-right font-medium">
                  Submitted
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {runs.map((run) => (
                <tr
                  key={run.id}
                  className={
                    requestedRunId === run.id ? "bg-surface-selected" : undefined
                  }
                >
                  <td className="px-3 py-1.5 font-mono text-[11px]">
                    v{run.contract_version}
                  </td>
                  <td className="px-2 py-1.5 capitalize">{run.status}</td>
                  <td className="px-2 py-1.5 text-muted-foreground">
                    {run.engine}
                  </td>
                  <td className="px-3 py-1.5 text-right text-muted-foreground">
                    {formatDateTime(run.created_at, locale, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
                  </td>
                </tr>
              ))}
              {!loading && runs.length === 0 ? (
                <tr>
                  <td
                    colSpan={4}
                    className="px-3 py-5 text-center text-muted-foreground"
                  >
                    No resolution runs for {entityTypeLabel}.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      ) : (
        <ResolutionDecisionTable
          decisions={decisions}
          projects={projects}
          loading={loading}
          error={error}
          decisionStatus={decisionStatus}
          onSelect={setSelectedDecision}
        />
      )}
      {view === "decisions" && (
        <ResolutionDecisionPaging
          offset={offset}
          count={decisions.length}
          loading={loading}
          onOffset={setOffset}
        />
      )}
      <ResolutionDecisionDetailDialog
        decision={selectedDecision}
        projectId={projectId}
        projects={projects}
        busy={selectedDecision ? action === selectedDecision.id : false}
        onClose={() => setSelectedDecision(null)}
        onDecide={(decision, choice) => void decide(decision, choice)}
        onRepair={(decision) => void repair(decision)}
      />
    </div>
  );
}
