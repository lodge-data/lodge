import { formatRelativeAge } from "@/lib/format";

import type {
  ActionItem,
  DrReadiness,
  ObjectStorageDrillFailedKey,
  ObjectStorageReadiness,
  ObjectStorageRestoreDrill,
  RestoreDrill,
  WalgBaseBackups,
  WalgStatus,
} from "./types";
import { defineSourceText, defineText } from "@/lib/i18n";

const STATUS_COLORS: Record<string, string> = {
  ok: "text-emerald-500",
  warning: "text-yellow-500",
  advisory: "text-yellow-500",
  failed: "text-destructive",
  success: "text-emerald-500",
  queued: "text-blue-500",
  running: "text-yellow-500",
  failure: "text-destructive",
  cancelled: "text-muted-foreground",
  not_applicable: "text-muted-foreground",
};

export function statusClass(status: string): string {
  return STATUS_COLORS[status] ?? "text-muted-foreground";
}

export function gateLabel(name: string): string {
  return name.replaceAll("_", " ");
}

export function objectFailureLabel(
  failure: ObjectStorageDrillFailedKey,
): string {
  if (failure.reason.includes("missing in configured object storage")) {
    return defineSourceText("Database references a blob that is not present in the configured object store.");
  }
  return failure.reason;
}

export function pitrProgressLabel(drill: RestoreDrill): string {
  if (drill.status === "queued") return defineSourceText("Waiting for worker");
  if (drill.status === "success") return defineSourceText("Verified");
  if (drill.status === "failure") return defineSourceText("Failed");
  if (drill.status === "cancelled") return defineSourceText("Cancelled");
  return drill.progress_phase?.replaceAll("_", " ") || defineSourceText("Running");
}

export function pitrProgressDetail(drill: RestoreDrill): string {
  const message =
    drill.progress_message ||
    (drill.status === "queued"
      ? defineSourceText("A worker will claim this drill and start the configured restore command.")
      : defineSourceText("The restore drill is running."));
  const updated = drill.progress_updated_at
    ? ` Last update ${formatRelativeAge(drill.progress_updated_at)}.`
    : "";
  return `${message}${updated}`;
}

export function objectDrillProgressLabel(
  drill: ObjectStorageRestoreDrill,
): string {
  if (drill.status === "queued") return defineSourceText("Waiting for worker");
  if (drill.status === "success") return defineSourceText("Verified");
  if (drill.status === "failure") return defineSourceText("Failed");
  if (drill.status === "cancelled") return defineSourceText("Cancelled");
  return drill.progress_phase?.replaceAll("_", " ") || defineSourceText("Running");
}

export function objectDrillProgressDetail(
  drill: ObjectStorageRestoreDrill,
): string {
  const message =
    drill.progress_message ||
    (drill.status === "queued"
      ? defineSourceText("A worker will claim this drill and start checking sampled objects.")
      : defineSourceText("The object-storage drill is checking sampled objects."));
  const updated = drill.progress_updated_at
    ? ` Last update ${formatRelativeAge(drill.progress_updated_at)}.`
    : "";
  return `${message}${updated}`;
}

export function buildDrDashboardSummary({
  readiness,
  walgStatus,
  baseBackups,
  drills,
  objectStorage,
}: {
  readiness: DrReadiness | null;
  walgStatus: WalgStatus | null;
  baseBackups: WalgBaseBackups | null;
  drills: RestoreDrill[];
  objectStorage: ObjectStorageReadiness | null;
}) {
  const failedGates = (readiness?.gates ?? []).filter(
    (gate) => gate.status === "failed",
  );
  const lastBackup = baseBackups?.runs[0] ?? null;
  const lastDrill = drills[0] ?? null;
  const objectStorageFailed = (objectStorage?.gates ?? []).filter(
    (gate) => gate.status === "failed",
  );
  const pitrReady = Boolean(readiness?.ready);
  const baseBackupHealthy = lastBackup?.status === "success";
  const restoreDrillHealthy = lastDrill?.status === "success";
  const objectStorageAuditBlocked = objectStorageFailed.length > 0;
  const objectStorageAccessDenied = objectStorageFailed.some((gate) =>
    gate.message.toLowerCase().includes("accessdenied"),
  );
  const overallStatus = !readiness
    ? defineSourceText("Checking recovery posture...")
    : !pitrReady || !walgStatus?.installed || !baseBackupHealthy
      ? defineSourceText("Action required before you can rely on recovery")
      : objectStorageAuditBlocked
        ? defineSourceText(
            "Database recovery is ready; object-storage proof is blocked",
          )
        : !restoreDrillHealthy
          ? defineSourceText(
              "Recovery is configured; prove it with a restore drill",
            )
          : defineSourceText("Recovery posture is healthy");
  const overallDetail = !readiness
    ? defineSourceText(
        "Lodge is checking database, WAL archive, snapshot, and object-storage controls.",
      )
    : !pitrReady
      ? defineSourceText(
          "Postgres is not fully configured for point-in-time recovery.",
        )
      : !walgStatus?.installed
        ? defineSourceText(
            "WAL-G is not callable, so Lodge cannot confirm or create base backups.",
          )
        : !baseBackupHealthy
          ? defineSourceText(
              "WAL is archiving, but there is no successful base backup anchoring restore.",
            )
          : objectStorageAuditBlocked
            ? objectStorageAccessDenied
              ? defineSourceText(
                  "The database can be restored, but the S3 user cannot read bucket durability settings.",
                )
              : defineSourceText(
                  "The database can be restored, but object-storage durability needs attention.",
                )
            : !restoreDrillHealthy
              ? defineSourceText(
                  "The required pieces are present. A restore drill is the remaining proof.",
                )
              : defineSourceText(
                  "PITR, WAL-G, base backups, object storage, and restore drills are all green.",
                );
  const actionItems: ActionItem[] = [];
  if (!pitrReady) {
    for (const gate of failedGates) {
      actionItems.push({
        title: defineText("Fix {value0}", { value0: gateLabel(gate.name) }),
        detail: gate.message,
        severity: "critical",
      });
    }
  }
  if (walgStatus && !walgStatus.installed) {
    actionItems.push({
      title: defineText("Install or configure WAL-G"),
      detail:
        walgStatus.error ??
        defineText(
          "Set LODGE_WALG_BIN and WAL-G storage credentials so base backups can run.",
        ),
      severity: "critical",
    });
  }
  if (readiness && pitrReady && !baseBackupHealthy) {
    actionItems.push({
      title: defineText("Create a WAL-G base backup"),
      detail: defineText(
        "WAL is archiving, but recovery needs a successful base backup to restore from.",
      ),
      severity: "critical",
    });
  }
  if (objectStorageAuditBlocked) {
    actionItems.push({
      title: objectStorageAccessDenied
        ? defineText("Grant S3 durability-audit permissions")
        : defineText("Fix object-storage durability"),
      detail: objectStorageAccessDenied
        ? defineText(
            "Allow GetBucketVersioning, GetEncryptionConfiguration, GetLifecycleConfiguration, and GetReplicationConfiguration on the object bucket.",
          )
        : objectStorageFailed.map((gate) => gate.message).join(" "),
      severity: "warning",
    });
  }
  if (baseBackupHealthy && !restoreDrillHealthy) {
    actionItems.push({
      title: defineText("Run a restore drill"),
      detail: defineText(
        "Configuration is green, but a restore drill is the evidence that recovery actually works end to end.",
      ),
      severity: "proof",
    });
  }
  return {
    actionItems,
    baseBackupHealthy,
    failedGates,
    lastBackup,
    lastDrill,
    objectStorageFailed,
    overallDetail,
    overallStatus,
    pitrReady,
    restoreDrillHealthy,
  };
}
