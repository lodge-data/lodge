import {
  IconLoader2,
  IconPlayerPlay,
  IconPlayerStop,
} from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { formatBytes, formatDateTime } from "@/lib/format";

import {
  objectDrillProgressDetail,
  objectDrillProgressLabel,
  objectFailureLabel,
  pitrProgressDetail,
  pitrProgressLabel,
  statusClass,
} from "./helpers";
import type {
  ObjectStorageRestoreDrill,
  ObjectStorageRestoreDrills,
  RestoreDrill,
  RestoreDrills,
  WalgBaseBackups,
  WalgStatus,
} from "./types";
import { useI18n } from "@/lib/i18n";

export function WalgBaseBackupsSection({
  walgStatus,
  baseBackups,
}: {
  walgStatus: WalgStatus | null;
  baseBackups: WalgBaseBackups | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <section>
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold">{i18nT("WAL-G base backups")}</h2>
        <Link
          to="/admin/backups"
          className="text-xs text-muted-foreground underline"
        >
          {i18nT("Database snapshots")}
        </Link>
      </div>
      {!walgStatus?.installed ? (
        <p className="text-xs text-muted-foreground">
          {i18nRich(
            "wal-g binary is not callable from the api container. {value0}",
            {
              value0:
                walgStatus?.error ?? i18nT("See operating.md for installation steps."),
            },
          )}
        </p>
      ) : !baseBackups || baseBackups.runs.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          {i18nRich(
            "No base-backup runs recorded. Trigger one via <tag0> {value0} </tag0> or wire the host cron entry.",
            {
              value0: "POST /api/admin/dr/walg/base-backups",
              tag0: (chunks) => (
                <code className="rounded bg-muted px-1 py-0.5">{chunks}</code>
              ),
            },
          )}
        </p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
              <th className="px-2 py-1">{i18nT("Started")}</th>
              <th className="px-2 py-1">{i18nT("Status")}</th>
              <th className="px-2 py-1">{i18nT("Backup name")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Size")}</th>
              <th className="px-2 py-1">{i18nT("Source")}</th>
            </tr>
          </thead>
          <tbody>
            {baseBackups.runs.slice(0, 10).map((run) => (
              <tr key={run.id} className="border-t border-border">
                <td className="px-2 py-1 text-xs">
                  {formatDateTime(run.started_at)}
                </td>
                <td
                  className={`px-2 py-1 text-xs font-medium ${statusClass(run.status)}`}
                >
                  {run.status}
                </td>
                <td className="px-2 py-1 font-mono text-xs">
                  {run.backup_name ?? "-"}
                </td>
                <td className="px-2 py-1 text-right tabular-nums">
                  {formatBytes(run.size_bytes)}
                </td>
                <td className="px-2 py-1 text-xs text-muted-foreground">
                  {run.source}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

export function PitrRestoreDrillsSection({
  drills,
  pitrDrillRunning,
  cancellingPitrDrillId,
  onTriggerPitrDrill,
  onCancelPitrDrill,
}: {
  drills: RestoreDrills | null;
  pitrDrillRunning: boolean;
  cancellingPitrDrillId: string | null;
  onTriggerPitrDrill: () => void;
  onCancelPitrDrill: (drillId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <section>
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold">
          {i18nT("PITR restore drills")}
        </h2>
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
          {i18nRich("Run drill")}
        </Button>
      </div>
      {!drills || drills.drills.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          {i18nRich(
            "No drills recorded. The drill is operator-triggered - see <tag0> {value0} </tag0> for the host cron template.",
            {
              value0: "scripts/dr/dr-pitr-drill.sh.template",
              tag0: (chunks) => (
                <code className="rounded bg-muted px-1 py-0.5">{chunks}</code>
              ),
            },
          )}
        </p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
              <th className="px-2 py-1">{i18nT("Started")}</th>
              <th className="px-2 py-1">{i18nT("Status")}</th>
              <th className="px-2 py-1">{i18nT("Current step")}</th>
              <th className="px-2 py-1">{i18nT("Alembic head")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Users")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Projects")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Docs")}</th>
              <th className="px-2 py-1">{i18nT("Error")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Action")}</th>
            </tr>
          </thead>
          <tbody>
            {drills.drills.slice(0, 10).map((drill) => (
              <PitrRestoreDrillRow
                key={drill.id}
                drill={drill}
                cancellingPitrDrillId={cancellingPitrDrillId}
                onCancelPitrDrill={onCancelPitrDrill}
              />
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function PitrRestoreDrillRow({
  drill,
  cancellingPitrDrillId,
  onCancelPitrDrill,
}: {
  drill: RestoreDrill;
  cancellingPitrDrillId: string | null;
  onCancelPitrDrill: (drillId: string) => void;
}) {
  const { rich: i18nRich } = useI18n();
  const cancellable = drill.status === "queued" || drill.status === "running";
  return (
    <tr className="border-t border-border">
      <td className="px-2 py-1 text-xs">{formatDateTime(drill.started_at)}</td>
      <td
        className={`px-2 py-1 text-xs font-medium ${statusClass(drill.status)}`}
      >
        {drill.status}
      </td>
      <td className="px-2 py-1 text-xs">
        <div className="font-medium">{pitrProgressLabel(drill)}</div>
        {cancellable && (
          <div
            className="max-w-[360px] truncate text-muted-foreground"
            title={pitrProgressDetail(drill)}
          >
            {pitrProgressDetail(drill)}
          </div>
        )}
      </td>
      <td className="px-2 py-1 font-mono text-xs">
        {drill.restored_alembic_revision ?? "-"}
      </td>
      <td className="px-2 py-1 text-right tabular-nums text-xs">
        {drill.user_count ?? "-"}
      </td>
      <td className="px-2 py-1 text-right tabular-nums text-xs">
        {drill.project_count ?? "-"}
      </td>
      <td className="px-2 py-1 text-right tabular-nums text-xs">
        {drill.document_count ?? "-"}
      </td>
      <td className="px-2 py-1 text-xs text-muted-foreground">
        {drill.error_text ? (
          <span className="text-destructive" title={drill.error_text}>
            {drill.error_text.split("\n")[0].slice(0, 80)}
          </span>
        ) : (
          "-"
        )}
      </td>
      <td className="px-2 py-1 text-right">
        {cancellable ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => onCancelPitrDrill(drill.id)}
            disabled={cancellingPitrDrillId === drill.id}
          >
            {cancellingPitrDrillId === drill.id ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerStop className="mr-1.5 h-3.5 w-3.5" />
            )}{" "}
            {i18nRich("Cancel")}
          </Button>
        ) : (
          <span className="text-xs text-muted-foreground">-</span>
        )}
      </td>
    </tr>
  );
}

export function ObjectStorageRestoreDrillsSection({
  objectDrills,
  objectDrillRunning,
  cancellingObjectDrillId,
  onTriggerObjectDrill,
  onCancelObjectDrill,
}: {
  objectDrills: ObjectStorageRestoreDrills | null;
  objectDrillRunning: boolean;
  cancellingObjectDrillId: string | null;
  onTriggerObjectDrill: () => void;
  onCancelObjectDrill: (drillId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <section>
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold">
          {i18nT("Object-storage restore drills")}
        </h2>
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
          {i18nRich("Run drill")}
        </Button>
      </div>
      {!objectDrills || objectDrills.drills.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          {i18nRich(
            "No drills recorded. The drill is operator-triggered - see <tag0> {value0} </tag0> for the cron-friendly invocation.",
            {
              value0: "python -m backend.scripts.ops.object_storage_restore_drill run",
              tag0: (chunks) => (
                <code className="rounded bg-muted px-1 py-0.5">{chunks}</code>
              ),
            },
          )}
        </p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
              <th className="px-2 py-1">{i18nT("Started")}</th>
              <th className="px-2 py-1">{i18nT("Status")}</th>
              <th className="px-2 py-1">{i18nT("Current step")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Sample")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Success")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Failed")}</th>
              <th className="px-2 py-1">{i18nT("First failure")}</th>
              <th className="px-2 py-1 text-right">{i18nT("Action")}</th>
            </tr>
          </thead>
          <tbody>
            {objectDrills.drills.slice(0, 10).map((drill) => (
              <ObjectStorageRestoreDrillRow
                key={drill.id}
                drill={drill}
                cancellingObjectDrillId={cancellingObjectDrillId}
                onCancelObjectDrill={onCancelObjectDrill}
              />
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function ObjectStorageRestoreDrillRow({
  drill,
  cancellingObjectDrillId,
  onCancelObjectDrill,
}: {
  drill: ObjectStorageRestoreDrill;
  cancellingObjectDrillId: string | null;
  onCancelObjectDrill: (drillId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const cancellable = drill.status === "queued" || drill.status === "running";
  const firstFailure = drill.failed_keys?.[0];
  const firstFailureLabel = firstFailure
    ? objectFailureLabel(firstFailure)
    : null;
  return (
    <tr className="border-t border-border">
      <td className="px-2 py-1 text-xs">{formatDateTime(drill.started_at)}</td>
      <td
        className={`px-2 py-1 text-xs font-medium ${statusClass(drill.status)}`}
      >
        {drill.status}
      </td>
      <td className="px-2 py-1 text-xs">
        <div className="font-medium">{objectDrillProgressLabel(drill)}</div>
        {cancellable && (
          <div
            className="max-w-[360px] truncate text-muted-foreground"
            title={objectDrillProgressDetail(drill)}
          >
            {objectDrillProgressDetail(drill)}
          </div>
        )}
      </td>
      <td className="px-2 py-1 text-right tabular-nums text-xs">
        {drill.sample_size ?? "-"}
      </td>
      <td className="px-2 py-1 text-right tabular-nums text-xs">
        {drill.success_count ?? "-"}
      </td>
      <td className="px-2 py-1 text-right tabular-nums text-xs">
        {drill.failure_count ?? "-"}
      </td>
      <td className="px-2 py-1 text-xs text-muted-foreground">
        {drill.error_text ? (
          <span className="text-destructive" title={drill.error_text}>
            {drill.error_text.split("\n")[0].slice(0, 60)}
          </span>
        ) : firstFailure ? (
          <span
            className="text-destructive"
            title={i18nT("{value0}: {value1}", {
              value0: firstFailure.key,
              value1: firstFailure.reason,
            })}
          >
            {firstFailureLabel}
          </span>
        ) : (
          "-"
        )}
      </td>
      <td className="px-2 py-1 text-right">
        {cancellable ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => onCancelObjectDrill(drill.id)}
            disabled={cancellingObjectDrillId === drill.id}
          >
            {cancellingObjectDrillId === drill.id ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconPlayerStop className="mr-1.5 h-3.5 w-3.5" />
            )}{" "}
            {i18nRich("Cancel")}
          </Button>
        ) : (
          <span className="text-xs text-muted-foreground">-</span>
        )}
      </td>
    </tr>
  );
}
