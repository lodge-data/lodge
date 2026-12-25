import {
  IconAlertTriangle,
  IconLoader2,
  IconPlayerPlay,
  IconPlayerStop,
  IconShieldCheck,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { formatRelativeAge } from "@/lib/format";

import {
  objectDrillProgressDetail,
  objectDrillProgressLabel,
  pitrProgressDetail,
  pitrProgressLabel,
  statusClass,
} from "./helpers";
import type {
  ActionItem,
  ObjectStorageRestoreDrill,
  RestoreDrill,
  WalgRun,
} from "./types";
import { defineSourceText, useI18n, sourceText } from "@/lib/i18n";

export function DrillInProgressBanner({
  runningPitrDrill,
  runningObjectDrill,
  cancellingPitrDrillId,
  cancellingObjectDrillId,
  onCancelPitrDrill,
  onCancelObjectDrill,
}: {
  runningPitrDrill: RestoreDrill | null;
  runningObjectDrill: ObjectStorageRestoreDrill | null;
  cancellingPitrDrillId: string | null;
  cancellingObjectDrillId: string | null;
  onCancelPitrDrill: (drillId: string) => void;
  onCancelObjectDrill: (drillId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  if (!runningPitrDrill && !runningObjectDrill) return null;
  return (
    <div className="rounded-lg border border-blue-400/40 bg-blue-500/5 p-3">
      <div className="flex items-center gap-2 text-sm font-medium">
        <IconLoader2 size={15} className="animate-spin text-blue-500" />
        {i18nT("Restore drill in progress")}
        {runningPitrDrill ? (
          <Button
            size="sm"
            variant="outline"
            className="ml-auto h-7"
            onClick={() => onCancelPitrDrill(runningPitrDrill.id)}
            disabled={cancellingPitrDrillId === runningPitrDrill.id}
          >
            {cancellingPitrDrillId === runningPitrDrill.id ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerStop className="mr-1.5 h-3.5 w-3.5" />
            )}{" "}
            {i18nT("Cancel")}
          </Button>
        ) : runningObjectDrill ? (
          <Button
            size="sm"
            variant="outline"
            className="ml-auto h-7"
            onClick={() => onCancelObjectDrill(runningObjectDrill.id)}
            disabled={cancellingObjectDrillId === runningObjectDrill.id}
          >
            {cancellingObjectDrillId === runningObjectDrill.id ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerStop className="mr-1.5 h-3.5 w-3.5" />
            )}{" "}
            {i18nT("Cancel")}
          </Button>
        ) : null}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">
        {runningPitrDrill
          ? runningPitrDrill.status === "queued"
            ? i18nT(
                "PITR drill queued {value0}. A worker will claim it and the page will refresh until verification finishes.",
                { value0: formatRelativeAge(runningPitrDrill.started_at) },
              )
            : i18nT("PITR drill {value0} · started {value1}. {value2}", {
                value0: pitrProgressLabel(runningPitrDrill),
                value1: formatRelativeAge(runningPitrDrill.started_at),
                value2: pitrProgressDetail(runningPitrDrill),
              })
          : runningObjectDrill
            ? runningObjectDrill.status === "queued"
              ? i18nT(
                  "Blob drill queued {value0}. A worker will claim it and the page will refresh until the sampled objects are checked.",
                  { value0: formatRelativeAge(runningObjectDrill.started_at) },
                )
              : i18nT("Blob drill {value0} · started {value1}. {value2}", {
                  value0: objectDrillProgressLabel(runningObjectDrill),
                  value1: formatRelativeAge(runningObjectDrill.started_at),
                  value2: objectDrillProgressDetail(runningObjectDrill),
                })
            : i18nT(
                "The drill command has been accepted. The page will refresh until the durable run row appears.",
              )}
      </p>
    </div>
  );
}

export function RecoveryOverview({
  actionItems,
  baseBackupHealthy,
  lastBackup,
  lastDrill,
  objectStorageFailedCount,
  overallDetail,
  overallStatus,
  pitrReady,
  pitrDrillRunning,
  objectDrillRunning,
  onTriggerPitrDrill,
  onTriggerObjectDrill,
}: {
  actionItems: ActionItem[];
  baseBackupHealthy: boolean;
  lastBackup: WalgRun | null;
  lastDrill: RestoreDrill | null;
  objectStorageFailedCount: number;
  overallDetail: string;
  overallStatus: string;
  pitrReady: boolean;
  pitrDrillRunning: boolean;
  objectDrillRunning: boolean;
  onTriggerPitrDrill: () => void;
  onTriggerObjectDrill: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="rounded-lg border border-border bg-background">
      <div className="flex flex-col gap-3 border-b border-border p-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs font-medium uppercase text-muted-foreground">
            {pitrReady && baseBackupHealthy ? (
              <IconShieldCheck size={15} className="text-emerald-500" />
            ) : (
              <IconAlertTriangle size={15} className="text-destructive" />
            )}{" "}
            {i18nT("{value0} Recovery answer", { value0: " " })}
          </div>
          <h2 className="mt-1 text-xl font-semibold">{overallStatus}</h2>
          <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
            {overallDetail}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={onTriggerPitrDrill}
            disabled={pitrDrillRunning}
          >
            {pitrDrillRunning ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerPlay className="mr-1.5 h-3.5 w-3.5" />
            )}{" "}
            {i18nT("{value0} PITR drill", { value0: " " })}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={onTriggerObjectDrill}
            disabled={objectDrillRunning}
          >
            {objectDrillRunning ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerPlay className="mr-1.5 h-3.5 w-3.5" />
            )}{" "}
            {i18nT("{value0} Blob drill", { value0: " " })}
          </Button>
        </div>
        <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4 lg:w-[520px]">
          <StatusTile
            label={defineSourceText("Database PITR")}
            value={pitrReady ? defineSourceText("Ready") : defineSourceText("Needs work")}
            className={
              pitrReady
                ? "font-medium text-emerald-600"
                : "font-medium text-destructive"
            }
          />
          <StatusTile
            label={defineSourceText("WAL-G backup")}
            value={
              lastBackup
                ? `${lastBackup.status} · ${formatRelativeAge(lastBackup.started_at)}`
                : defineSourceText("Missing")
            }
            className={`font-medium ${statusClass(lastBackup?.status ?? "")}`}
          />
          <StatusTile
            label={defineSourceText("Restore proof")}
            value={lastDrill ? lastDrill.status : defineSourceText("Not run")}
            className={`font-medium ${statusClass(lastDrill?.status ?? "")}`}
          />
          <StatusTile
            label={defineSourceText("Blob storage")}
            value={objectStorageFailedCount > 0 ? defineSourceText("Audit blocked") : defineSourceText("OK")}
            className={
              objectStorageFailedCount > 0
                ? "font-medium text-amber-600"
                : "font-medium text-emerald-600"
            }
          />
        </div>
      </div>
      <div className="p-4">
        <div className="mb-2 text-sm font-medium">
          {actionItems.length === 0
            ? i18nT("No action needed")
            : i18nT("Next actions")}
        </div>
        {actionItems.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {i18nT(
              "Recovery controls are green. Keep scheduled snapshots, WAL-G base backups, and restore drills running on their normal cadence.",
            )}
          </p>
        ) : (
          <div className="grid gap-2 lg:grid-cols-2">
            {actionItems.map((item) => (
              <ActionItemCard
                key={`${item.severity}-${sourceText(item.title)}`}
                item={item}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function StatusTile({
  label,
  value,
}: {
  label: string;
  value: string;
  className: string;
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}

function ActionItemCard({ item }: { item: ActionItem }) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className={`rounded border p-3 ${
        item.severity === "critical"
          ? "border-destructive/40 bg-destructive/5"
          : item.severity === "warning"
            ? "border-amber-400/50 bg-amber-500/5"
            : "border-blue-400/40 bg-blue-500/5"
      }`}
    >
      <div className="text-sm font-medium">{i18nT(item.title)}</div>
      <p className="mt-1 text-xs text-muted-foreground">{i18nT(item.detail)}</p>
    </div>
  );
}
