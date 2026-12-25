import { IconRefresh } from "@tabler/icons-react";
import { useState } from "react";

import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { runOperationNow } from "@/modules/operations/entityAttentionApi";
import { warnNotApplied } from "@/modules/operations/notAppliedToast";
import { startManagedPipelineRun } from "@/modules/pipelines/managedPipelineRunsApi";

import { producerLabel, staleReason, type ComputedValue } from "./computedValuesModel";
import { ValueFlag } from "./ValueFlag";

/** The amber "Stale" flag on a computed value whose inputs changed since its run. */
export function StaleValueFlag({ value }: { value: ComputedValue | undefined }) {
  const { t: i18nT } = useI18n();
  if (!value?.stale) return null;
  return (
    <ValueFlag
      label={i18nT("Stale")}
      tip={staleReason(value, i18nT)}
      testId="computed-value-stale-flag"
    />
  );
}

type RerunState =
  | { status: "idle" }
  | { status: "running" }
  | { status: "started" }
  | { status: "error"; message: string };

/**
 * Under an expanded fact: who computed the value and when, why it is stale,
 * and a control that produces it again through the same governed run.
 */
export function ComputedValueNotice({
  value,
  onRerun,
}: {
  value: ComputedValue;
  /** Called after an operation re-run finishes, to reload the record. */
  onRerun: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [rerun, setRerun] = useState<RerunState>({ status: "idle" });
  const computed = value.computed_at
    ? i18nT("{producer} on {date}", {
        producer: producerLabel(value, i18nT),
        date: formatDateTime(value.computed_at),
      })
    : producerLabel(value, i18nT);
  const canRerun =
    value.stale &&
    value.rerun !== null &&
    (value.rerun.kind === "pipeline_run" || value.rerun.parameters !== undefined);

  async function runAgain() {
    const target = value.rerun;
    if (!target) return;
    setRerun({ status: "running" });
    try {
      if (target.kind === "operation_run") {
        warnNotApplied(
          await runOperationNow(
            target.operation_type_id,
            target.target_entity_id,
            target.parameters ?? {},
          ),
        );
        setRerun({ status: "idle" });
        await onRerun();
        return;
      }
      await startManagedPipelineRun(target.definition_id, {
        target_node_keys: [target.node_key],
      });
      setRerun({ status: "started" });
    } catch (error) {
      setRerun({
        status: "error",
        message: extractErrorMessage(error, i18nT("The re-run could not start.")),
      });
    }
  }

  return (
    <div
      className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1"
      data-testid="computed-value-notice"
    >
      <span className="min-w-0 break-words text-muted-foreground">{computed}</span>
      {value.stale ? (
        <span className="min-w-0 break-words text-amber-700 dark:text-amber-400">
          {staleReason(value, i18nT)}
        </span>
      ) : value.inputs_recorded ? (
        <span className="text-muted-foreground">{i18nT("Inputs unchanged since then.")}</span>
      ) : (
        <span className="text-muted-foreground">
          {i18nT("Its inputs were not recorded, so a change to them is not detected.")}
        </span>
      )}
      {canRerun ? (
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-6 gap-1 px-2 text-xs"
          disabled={rerun.status === "running" || rerun.status === "started"}
          onClick={() => void runAgain()}
          data-testid="computed-value-rerun"
        >
          <IconRefresh className="size-3" aria-hidden />
          {rerun.status === "running" ? i18nT("Re-running") : i18nT("Re-run")}
        </Button>
      ) : null}
      {rerun.status === "started" ? (
        <span className="text-muted-foreground" aria-live="polite">
          {i18nT("Pipeline run started. The value updates when it finishes.")}
        </span>
      ) : null}
      {rerun.status === "error" ? (
        <span className="text-destructive" role="alert">
          {rerun.message}
        </span>
      ) : null}
    </div>
  );
}
