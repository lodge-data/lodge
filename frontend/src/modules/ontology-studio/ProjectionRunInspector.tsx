import { useEffect, useEffectEvent, useState } from "react";
import { IconLoader2, IconTrash } from "@tabler/icons-react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { formatDateTime, formatNumber } from "@/lib/format";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { statusLabel } from "@/modules/admin/ontologyCompleteness/helpers";
import {
  humanize,
  purgePreviewDescription,
} from "@/modules/admin/ontologyProjectionRuns/formatters";
import type {
  ProjectionRunDetailItem,
  ProjectionRunPurgePreview,
} from "@/modules/admin/ontologyProjectionRuns/types";
import { tabularEntityMappingId } from "@/modules/tabular-ontology/api";
import { MappingPurgeLoader } from "@/modules/tabular-ontology/MappingPurgeControl";
import { useConfirm } from "@/providers/ConfirmProvider";

import {
  ErrorNote,
  FieldRow,
  Inspector,
  InspectorSection,
  StatusChip,
} from "./ui";
import { lifecycleTone } from "./uiHelpers";
import { isOntologyRunActive } from "./ontologyRunModel";
import {
  ProjectionStageProgress,
  ProjectionExtractionSummary,
} from "./ProjectionRunProgress";

export function ProjectionRunInspector({
  runId,
  reloadNonce,
  onDetail,
  onChanged,
  onClose,
}: {
  runId: string;
  reloadNonce: number;
  onDetail?: (item: ProjectionRunDetailItem) => void;
  onChanged: () => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [item, setItem] = useState<ProjectionRunDetailItem | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [purging, setPurging] = useState(false);

  const publishDetail = useEffectEvent((response: ProjectionRunDetailItem) =>
    onDetail?.(response),
  );

  useEffect(() => {
    let cancelled = false;
    setError(null);
    void apiFetch<ProjectionRunDetailItem>(
      `/admin/ontology/projection-runs/${runId}`,
    )
      .then((response) => {
        if (!cancelled) {
          setItem((current) =>
            current?.completed_at && isOntologyRunActive(response.status)
              ? current
              : response,
          );
          publishDetail(response);
        }
      })
      .catch((cause) => {
        if (!cancelled) {
          setError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Failed to load projection run"),
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [reloadNonce, runId]);

  async function purge() {
    if (!item || purging) return;
    setPurging(true);
    try {
      const preview = await apiFetch<ProjectionRunPurgePreview>(
        `/admin/ontology/projection-runs/${item.id}/purge-preview`,
        {
          method: "POST",
          body: JSON.stringify({
            projector_id: item.projector.projector_id,
            write_scope: item.write_scope,
          }),
        },
      );
      const approved = await confirm({
        title: i18nT("Purge projected ontology outputs?"),
        description: purgePreviewDescription(preview),
        confirmLabel: i18nT("Purge outputs"),
        variant: "destructive",
        requireText: preview.write_scope,
      });
      if (!approved) return;
      await apiFetch(`/admin/ontology/projection-runs/${item.id}/purge`, {
        method: "POST",
        body: JSON.stringify({
          projector_id: preview.projector_id,
          write_scope: preview.write_scope,
          confirm_write_scope: preview.write_scope,
        }),
      });
      toast.success(i18nT("Purged projected ontology outputs"));
      onChanged();
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : i18nT("Failed to purge projection outputs"),
      );
    } finally {
      setPurging(false);
    }
  }

  if (!item) {
    return (
      <Inspector title={i18nT("Projection run")} onClose={onClose}>
        {error ? (
          <ErrorNote message={error} />
        ) : (
          <p className="flex items-center gap-2 text-xs text-muted-foreground">
            <IconLoader2 className="h-4 w-4 animate-spin" />
            {i18nT("Loading projection run...")}
          </p>
        )}
      </Inspector>
    );
  }
  const mappingId = tabularEntityMappingId(item.projector.projector_id);

  return (
    <Inspector
      title={item.source.label}
      subtitle={item.projector.label}
      onClose={onClose}
      actions={
        <StatusChip tone={lifecycleTone(item.status)}>
          {statusLabel(item.status)}
        </StatusChip>
      }
    >
      <div>
        <InspectorSection label={defineSourceText("Progress")}>
          <div className="divide-y divide-border rounded border border-border">
            {item.stages.map((stage, index) => (
              <div
                key={stage.stage}
                className="flex min-w-0 items-start gap-2 px-2 py-1.5 text-xs"
              >
                <span className="w-4 shrink-0 text-right tabular-nums text-muted-foreground">
                  {index + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">
                    {humanize(stage.stage)}
                  </span>
                  <ProjectionStageProgress stage={stage} />
                  {stage.message ? (
                    <span className="block text-muted-foreground">
                      {stage.message}
                    </span>
                  ) : null}
                </span>
                <StatusChip tone={lifecycleTone(stage.status)}>
                  {statusLabel(stage.status)}
                </StatusChip>
              </div>
            ))}
          </div>
        </InspectorSection>

        <ProjectionRunOutputs item={item} />

        <InspectorSection label={defineSourceText("Timing")}>
          <FieldRow label={defineSourceText("Started")}>
            {formatDateTime(item.started_at)}
          </FieldRow>
          <FieldRow label={defineSourceText("Completed")}>
            {formatDateTime(item.completed_at)}
          </FieldRow>
          <FieldRow label={defineSourceText("Duration")}>
            {item.duration_seconds == null
              ? "—"
              : defineSourceText("{value0}s", {
                  value0: Math.round(item.duration_seconds),
                })}
          </FieldRow>
        </InspectorSection>

        {item.failure_summary || item.failure_samples.length > 0 ? (
          <InspectorSection label={defineSourceText("Problem")}>
            <p className="text-xs text-destructive">
              {item.failure_summary ?? item.failure_samples[0]}
            </p>
          </InspectorSection>
        ) : null}

        <InspectorSection label={defineSourceText("Audit")}>
          <FieldRow label={defineSourceText("Trigger")}>
            {humanize(item.trigger_kind)}
          </FieldRow>
          <FieldRow label={defineSourceText("Projector")}>
            <span className="break-all font-mono text-[11px]">
              {item.projector.projector_id}
            </span>
          </FieldRow>
          <FieldRow label={defineSourceText("Write scope")}>
            <span className="break-all font-mono text-[11px]">
              {item.write_scope}
            </span>
          </FieldRow>
          <FieldRow label={defineSourceText("Proof status")}>
            <StatusChip tone={lifecycleTone(item.proof.status)}>
              {statusLabel(item.proof.status)}
            </StatusChip>
          </FieldRow>
          <FieldRow label={defineSourceText("Checks covered")}>
            {formatNumber(item.proof.covered_invariant_names.length)}
          </FieldRow>
          {item.proof.failed_invariant_names.length > 0 ? (
            <FieldRow label={defineSourceText("Failed checks")}>
              <span className="break-words text-destructive">
                {item.proof.failed_invariant_names.join(", ")}
              </span>
            </FieldRow>
          ) : null}
          {item.proof.missing_invariant_names.length > 0 ? (
            <FieldRow label={defineSourceText("Missing checks")}>
              <span className="break-words text-amber-700 dark:text-amber-400">
                {item.proof.missing_invariant_names.join(", ")}
              </span>
            </FieldRow>
          ) : null}
          {mappingId ? null : (
            <Button
              size="sm"
              variant="destructive"
              className="mt-2 h-7"
              onClick={() => void purge()}
              disabled={purging}
            >
              {purging ? (
                <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <IconTrash className="h-3.5 w-3.5" />
              )}
              {i18nT("Purge projected outputs")}
            </Button>
          )}
        </InspectorSection>

        {mappingId ? (
          <InspectorSection label={defineSourceText("Mapping cleanup")}>
            <MappingPurgeLoader mappingId={mappingId} onChanged={onChanged} />
          </InspectorSection>
        ) : null}
      </div>
    </Inspector>
  );
}

export function ProjectionRunOutputs({
  item,
}: {
  item: Pick<ProjectionRunDetailItem, "status" | "metadata_json" | "counts">;
}) {
  const processedEntities = item.metadata_json.entity_count;
  const processedRelationships = item.metadata_json.relationship_count;
  const hasProcessedCounts =
    (item.status === "completed" || item.status === "completed_with_errors") &&
    (item.metadata_json.tabular_materialization_run_status === "completed" ||
      item.metadata_json.tabular_materialization_run_status ===
        "completed_with_errors") &&
    typeof processedEntities === "number" &&
    Number.isSafeInteger(processedEntities) &&
    processedEntities >= 0 &&
    typeof processedRelationships === "number" &&
    Number.isSafeInteger(processedRelationships) &&
    processedRelationships >= 0;
  return (
    <>
      <ProjectionExtractionSummary item={item} />
      {hasProcessedCounts ? (
        <InspectorSection label={defineSourceText("Processed in this run")}>
          <FieldRow label={defineSourceText("Entities")}>
            {formatNumber(processedEntities)}
          </FieldRow>
          <FieldRow label={defineSourceText("Relationships")}>
            {formatNumber(processedRelationships)}
          </FieldRow>
        </InspectorSection>
      ) : null}
      <InspectorSection label={defineSourceText("Last written by this run")}>
        <FieldRow label={defineSourceText("Entities")}>
          {formatNumber(item.counts.canonical_entities)}
        </FieldRow>
        <FieldRow label={defineSourceText("Relationships")}>
          {formatNumber(item.counts.canonical_relationships)}
        </FieldRow>
        <FieldRow label={defineSourceText("Profiles")}>
          {formatNumber(item.counts.entity_profiles)}
        </FieldRow>
        <FieldRow label={defineSourceText("Provenance records")}>
          {formatNumber(item.counts.property_provenance)}
        </FieldRow>
      </InspectorSection>
    </>
  );
}
