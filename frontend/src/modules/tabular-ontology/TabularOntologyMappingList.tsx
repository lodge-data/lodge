import {
  IconAlertTriangle,
  IconCircleCheck,
  IconGitBranch,
  IconLoader2,
  IconPlayerPlay,
} from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { formatNumber } from "@/lib/format";
import { getActiveLocale, useI18n } from "@/lib/i18n";
import {
  type TabularOntologyMapping,
  type TabularOntologyProjectorStatus,
  type TabularOntologyRun,
} from "./api";
import { MappingRepairControl } from "./MappingRepairControl";
import { MappingPurgeControl } from "./MappingPurgeControl";
import { MappingRefreshPauseControl } from "./MappingRefreshPauseControl";
import { MappingSourceWritebackControl } from "./MappingSourceWritebackControl";
import { isAutomaticRefreshPaused } from "./refreshPause";
import { TabularRunProgress } from "./TabularRunProgress";
import { RestoredMappingRun } from "./RestoredMappingRun";
import { UnresolvedTargetSamples } from "./UnresolvedTargetSamples";

interface Props {
  mappings: TabularOntologyMapping[];
  projectId: string;
  activeRun: TabularOntologyRun | null;
  busy: boolean;
  editingDisabled?: boolean;
  materializingId: string | null;
  onEdit: (mapping: TabularOntologyMapping) => void;
  onMaterialize: (mapping: TabularOntologyMapping) => void;
  onCancelMaterialization: () => void;
  onReload: () => Promise<void>;
  onError: (message: string) => void;
  /** False for a project member: every control below and the run-progress
   * read are gated on tenant.ontology.manage, so a member sees the mapping
   * summary (status, projector readiness, last run) and nothing it would be
   * refused. */
  canManage: boolean;
}

export function TabularOntologyMappingList({
  mappings,
  projectId,
  activeRun,
  busy,
  editingDisabled = false,
  materializingId,
  onEdit,
  onMaterialize,
  onCancelMaterialization,
  onReload,
  onError,
  canManage,
}: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (mappings.length === 0) return null;
  return (
    <ul className="space-y-2">
      {mappings.map((mapping) => (
        <li
          key={mapping.id}
          className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-muted/20 px-2 py-2 text-xs"
        >
          <MappingSummary mapping={mapping} projectId={projectId} />
          {canManage ? (
            <>
              <div className="flex flex-wrap justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  onClick={() => onEdit(mapping)}
                  disabled={busy || editingDisabled}
                >
                  {i18nT("Edit as draft")}
                </Button>
                {mapping.status === "active" ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={() => onMaterialize(mapping)}
                    disabled={busy}
                  >
                    {materializingId === mapping.id ? (
                      <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <IconPlayerPlay className="h-3.5 w-3.5" />
                    )}{" "}
                    {i18nRich("Materialize now")}
                  </Button>
                ) : null}
                <MappingRefreshPauseControl
                  mapping={mapping}
                  disabled={busy}
                  onReload={onReload}
                  onError={onError}
                />
                <MappingSourceWritebackControl mapping={mapping} disabled={busy} />
                <MappingRepairControl mapping={mapping} onReload={onReload} />
                <MappingPurgeControl
                  mapping={mapping}
                  onReload={onReload}
                  onError={onError}
                />
              </div>
              {activeRun?.mapping_id === mapping.id ? (
                <TabularRunProgress
                  run={activeRun}
                  onCancel={onCancelMaterialization}
                />
              ) : mapping.status === "active" &&
                mapping.projector_status?.last_run ? (
                <RestoredMappingRun
                  key={mapping.projector_status.last_run.id}
                  runId={mapping.projector_status.last_run.id}
                >
                  {(run, cancel, stopping) => (
                    <TabularRunProgress
                      run={run}
                      onCancel={cancel}
                      stopping={stopping}
                    />
                  )}
                </RestoredMappingRun>
              ) : null}
            </>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

function MappingSummary({
  mapping,
  projectId,
}: {
  mapping: TabularOntologyMapping;
  projectId: string;
}) {
  const { t: i18nT } = useI18n();
  const config = mapping.mapping_config;
  const identityColumns = Array.isArray(config?.identity_columns)
    ? config.identity_columns.filter(
        (item): item is string => typeof item === "string",
      )
    : [];
  const propertyCount = Array.isArray(config?.property_mappings)
    ? config.property_mappings.length
    : 0;
  const entityType =
    typeof config?.entity_type === "string" ? config.entity_type : "Unknown";
  return (
    <div className="min-w-0 flex-1 space-y-1">
      <div className="truncate font-medium">{mapping.name}</div>
      <div className="text-muted-foreground">
        {i18nT("v {value0} - {value1} - {value2}", {
          value0: mapping.version,
          value1: mapping.status,
          value2: entityType,
        })}
      </div>
      <div className="text-muted-foreground">
        {i18nT("Identity: {value0} · Properties: {value1} {value2}", {
          value0: identityColumns.join(", ") || i18nT("None"),
          value1: " ",
          value2: propertyCount,
        })}
        {config?.missing_source_row_policy === "keep"
          ? ` · ${i18nT("Keeps removed rows")}`
          : ""}
      </div>
      {mapping.status === "active" && isAutomaticRefreshPaused(mapping) ? (
        <div
          className="text-amber-700 dark:text-amber-200"
          data-testid="mapping-refresh-paused"
        >
          {i18nT(
            "Automatic runs paused. Source changes wait until you resume or materialize now.",
          )}
        </div>
      ) : null}
      {mapping.projector_status ? (
        <ProjectorStatusSummary
          status={mapping.projector_status}
          projectId={projectId}
        />
      ) : null}
    </div>
  );
}

function ProjectorStatusSummary({
  status,
  projectId,
}: {
  status: TabularOntologyProjectorStatus;
  projectId: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const problem =
    status.validation_errors[0] ??
    (status.missing_required_fields.length
      ? `Missing ${status.missing_required_fields.join(", ")}`
      : null);
  const lastRun = status.last_run;
  return (
    <div className="space-y-1 border-t border-border/70 pt-1.5 text-caption text-muted-foreground">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="inline-flex items-center gap-1">
          {status.graph_eligible ? (
            <IconCircleCheck className="h-3.5 w-3.5 text-emerald-600" />
          ) : (
            <IconAlertTriangle className="h-3.5 w-3.5 text-amber-600" />
          )}
          {status.graph_eligible ? i18nT("Ready") : i18nT("Needs attention")}
        </span>
        <span className="inline-flex items-center gap-1">
          <IconGitBranch className="h-3.5 w-3.5" />
          {status.policy_mode.replace(/_/g, " ")}
        </span>
        <span>
          {i18nRich("Preview: {value0}", {
            value0:
              status.preview_entity_count?.toLocaleString(getActiveLocale()) ??
              i18nT("unknown"),
          })}
        </span>
        <span>
          {i18nT("Last run:")}{" "}
          {lastRun?.projection_run_id ? (
            <Link
              to={`/admin/ontology-studio?project_id=${projectId}&section=extraction&tab=runs&run_id=${lastRun.projection_run_id}`}
              className="font-medium text-primary hover:underline"
            >
              {i18nRich("{value0}, {value1} entities", {
                value0: lastRun.status,
                value1: formatNumber(lastRun.entity_count),
              })}
            </Link>
          ) : (
            (lastRun?.status ?? i18nT("none"))
          )}
        </span>
      </div>
      <div className={problem ? "text-amber-700 dark:text-amber-200" : ""}>
        {problem ?? status.graph_eligible_reason}
      </div>
      <UnresolvedTargetSamples stageStatuses={lastRun?.stage_statuses} />
    </div>
  );
}
