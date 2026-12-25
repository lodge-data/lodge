import { IconLoader2, IconRefresh, IconShieldCheck } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";

import {
  DatabaseRecoveryGates,
  ObjectStorageGates,
} from "./drDashboard/DrDashboardGates";
import {
  DrillInProgressBanner,
  RecoveryOverview,
} from "./drDashboard/DrDashboardOverview";
import {
  ObjectStorageRestoreDrillsSection,
  PitrRestoreDrillsSection,
  WalgBaseBackupsSection,
} from "./drDashboard/DrDashboardTables";
import { buildDrDashboardSummary } from "./drDashboard/helpers";
import type {
  DrReadiness,
  ObjectStorageReadiness,
  ObjectStorageRestoreDrill,
  ObjectStorageRestoreDrillCancelResponse,
  ObjectStorageRestoreDrills,
  PitrRestoreDrillCancelResponse,
  PitrRestoreDrillTriggerResponse,
  RestoreDrills,
  WalgBaseBackups,
  WalgStatus,
} from "./drDashboard/types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AdminDrDashboard() {
  const { t: i18nT } = useI18n();
  const [readiness, setReadiness] = useState<DrReadiness | null>(null);
  const [walgStatus, setWalgStatus] = useState<WalgStatus | null>(null);
  const [baseBackups, setBaseBackups] = useState<WalgBaseBackups | null>(null);
  const [drills, setDrills] = useState<RestoreDrills | null>(null);
  const [objectStorage, setObjectStorage] =
    useState<ObjectStorageReadiness | null>(null);
  const [objectDrills, setObjectDrills] =
    useState<ObjectStorageRestoreDrills | null>(null);
  const [loading, setLoading] = useState(false);
  const [triggeringPitrDrill, setTriggeringPitrDrill] = useState(false);
  const [cancellingPitrDrillId, setCancellingPitrDrillId] = useState<
    string | null
  >(null);
  const [triggeringObjectDrill, setTriggeringObjectDrill] = useState(false);
  const [cancellingObjectDrillId, setCancellingObjectDrillId] = useState<
    string | null
  >(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    const results = await Promise.allSettled([
      apiFetch<DrReadiness>("/admin/dr/readiness"),
      apiFetch<WalgStatus>("/admin/dr/walg/status"),
      apiFetch<WalgBaseBackups>("/admin/dr/walg/base-backups"),
      apiFetch<RestoreDrills>("/admin/dr/restore-drills"),
      apiFetch<ObjectStorageReadiness>("/admin/dr/object-storage/readiness"),
      apiFetch<ObjectStorageRestoreDrills>(
        "/admin/dr/object-storage/restore-drills",
      ),
    ]);
    const errors: string[] = [];
    collectResult(results[0], setReadiness, errors, "readiness");
    collectResult(results[1], setWalgStatus, errors, "walg status");
    collectResult(results[2], setBaseBackups, errors, "walg base-backups");
    collectResult(results[3], setDrills, errors, "restore drills");
    collectResult(results[4], setObjectStorage, errors, "object storage");
    collectResult(results[5], setObjectDrills, errors, "object drills");
    if (errors.length) setError(errors.join(" · "));
    setLoading(false);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (!cancelled) void load();
    });
    return () => {
      cancelled = true;
    };
  }, [load]);

  const runningPitrDrill = drills?.drills.find(isQueuedOrRunningDrill) ?? null;
  const runningObjectDrill =
    objectDrills?.drills.find(isQueuedOrRunningDrill) ?? null;
  const pitrDrillRunning = Boolean(triggeringPitrDrill || runningPitrDrill);
  const objectDrillRunning = Boolean(
    triggeringObjectDrill || runningObjectDrill,
  );

  useEffect(() => {
    if (!pitrDrillRunning && !objectDrillRunning) return;
    const timer = window.setInterval(() => {
      void load();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [load, objectDrillRunning, pitrDrillRunning]);

  const summary = useMemo(
    () =>
      buildDrDashboardSummary({
        readiness,
        walgStatus,
        baseBackups,
        drills: drills?.drills ?? [],
        objectStorage,
      }),
    [baseBackups, drills?.drills, objectStorage, readiness, walgStatus],
  );

  const triggerPitrDrill = async () => {
    setTriggeringPitrDrill(true);
    setError(null);
    try {
      const result = await apiFetch<PitrRestoreDrillTriggerResponse>(
        "/admin/dr/restore-drills/run",
        { method: "POST" },
      );
      setDrills((current) => ({
        drills: [
          result.drill,
          ...(current?.drills ?? []).filter(
            (drill) => drill.id !== result.drill.id,
          ),
        ],
      }));
      toast.success(result.message || i18nT("PITR restore drill started"));
      await load();
    } catch (err) {
      const message =
        err instanceof Error ? err.message : defineSourceText("Could not start PITR drill");
      setError(message);
      toast.error(message);
    } finally {
      setTriggeringPitrDrill(false);
    }
  };

  const cancelPitrDrill = async (drillId: string) => {
    setCancellingPitrDrillId(drillId);
    setError(null);
    try {
      const result = await apiFetch<PitrRestoreDrillCancelResponse>(
        `/admin/dr/restore-drills/${drillId}/cancel`,
        { method: "POST" },
      );
      setDrills((current) => ({
        drills: (current?.drills ?? []).map((drill) =>
          drill.id === result.drill.id ? result.drill : drill,
        ),
      }));
      toast.success(result.message || i18nT("PITR restore drill cancelled"));
      await load();
    } catch (err) {
      const message =
        err instanceof Error ? err.message : defineSourceText("Could not cancel PITR drill");
      setError(message);
      toast.error(message);
    } finally {
      setCancellingPitrDrillId(null);
    }
  };

  const triggerObjectStorageDrill = async () => {
    setTriggeringObjectDrill(true);
    setError(null);
    try {
      const drill = await apiFetch<ObjectStorageRestoreDrill>(
        "/admin/dr/object-storage/restore-drills",
        { method: "POST" },
      );
      setObjectDrills((current) => ({
        drills: [
          drill,
          ...(current?.drills ?? []).filter((item) => item.id !== drill.id),
        ],
      }));
      toast.success(i18nT("Object-storage restore drill started"));
      await load();
    } catch (err) {
      const message =
        err instanceof Error
          ? err.message
          : defineSourceText("Could not start object-storage drill");
      setError(message);
      toast.error(message);
    } finally {
      setTriggeringObjectDrill(false);
    }
  };

  const cancelObjectStorageDrill = async (drillId: string) => {
    setCancellingObjectDrillId(drillId);
    setError(null);
    try {
      const result = await apiFetch<ObjectStorageRestoreDrillCancelResponse>(
        `/admin/dr/object-storage/restore-drills/${drillId}/cancel`,
        { method: "POST" },
      );
      setObjectDrills((current) => ({
        drills: (current?.drills ?? []).map((drill) =>
          drill.id === result.drill.id ? result.drill : drill,
        ),
      }));
      toast.success(
        result.message || i18nT("Object-storage restore drill cancelled"),
      );
      await load();
    } catch (err) {
      const message =
        err instanceof Error
          ? err.message
          : defineSourceText("Could not cancel object-storage drill");
      setError(message);
      toast.error(message);
    } finally {
      setCancellingObjectDrillId(null);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-2 pb-2 pt-2">
        <IconShieldCheck size={18} className="text-muted-foreground" />
        <h1 className="text-lg font-semibold">{i18nT("Disaster recovery")}</h1>
        <div className="ml-auto">
          <Button
            variant="ghost"
            size="sm"
            onClick={load}
            disabled={loading}
            aria-label={i18nT("Refresh")}
          >
            <IconRefresh size={14} className={loading ? "animate-spin" : ""} />
          </Button>
        </div>
      </div>
      <Separator />

      {error && (
        <p className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      )}

      <div className="flex-1 space-y-6 overflow-y-auto p-3">
        {loading && !readiness && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <IconLoader2 size={14} className="animate-spin" />
            {i18nT("Loading...")}
          </div>
        )}

        <DrillInProgressBanner
          runningPitrDrill={runningPitrDrill}
          runningObjectDrill={runningObjectDrill}
          cancellingPitrDrillId={cancellingPitrDrillId}
          cancellingObjectDrillId={cancellingObjectDrillId}
          onCancelPitrDrill={cancelPitrDrill}
          onCancelObjectDrill={cancelObjectStorageDrill}
        />

        {readiness && (
          <RecoveryOverview
            actionItems={summary.actionItems}
            baseBackupHealthy={summary.baseBackupHealthy}
            lastBackup={summary.lastBackup}
            lastDrill={summary.lastDrill}
            objectStorageFailedCount={summary.objectStorageFailed.length}
            overallDetail={summary.overallDetail}
            overallStatus={summary.overallStatus}
            pitrReady={summary.pitrReady}
            pitrDrillRunning={pitrDrillRunning}
            objectDrillRunning={objectDrillRunning}
            onTriggerPitrDrill={triggerPitrDrill}
            onTriggerObjectDrill={triggerObjectStorageDrill}
          />
        )}

        <DatabaseRecoveryGates readiness={readiness} />
        <ObjectStorageGates objectStorage={objectStorage} />
        <WalgBaseBackupsSection
          walgStatus={walgStatus}
          baseBackups={baseBackups}
        />
        <PitrRestoreDrillsSection
          drills={drills}
          pitrDrillRunning={pitrDrillRunning}
          cancellingPitrDrillId={cancellingPitrDrillId}
          onTriggerPitrDrill={triggerPitrDrill}
          onCancelPitrDrill={cancelPitrDrill}
        />
        <ObjectStorageRestoreDrillsSection
          objectDrills={objectDrills}
          objectDrillRunning={objectDrillRunning}
          cancellingObjectDrillId={cancellingObjectDrillId}
          onTriggerObjectDrill={triggerObjectStorageDrill}
          onCancelObjectDrill={cancelObjectStorageDrill}
        />
      </div>
    </div>
  );
}

function collectResult<T>(
  result: PromiseSettledResult<T>,
  setter: (value: T) => void,
  errors: string[],
  label: string,
) {
  if (result.status === "fulfilled") {
    setter(result.value);
    return;
  }
  errors.push(`${label}: ${result.reason?.message ?? result.reason}`);
}

function isQueuedOrRunningDrill<
  T extends { status: "queued" | "running" | string },
>(drill: T): boolean {
  return drill.status === "queued" || drill.status === "running";
}
