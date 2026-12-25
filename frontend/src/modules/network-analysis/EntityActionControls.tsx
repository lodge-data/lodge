import { IconPlayerPlay, IconX } from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  cancelOperationRun,
  executeOperationRun,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import {
  proposeOperationRun,
  type EntityOperationType,
} from "@/modules/operations/entityAttentionApi";
import { warnNotApplied } from "@/modules/operations/notAppliedToast";
import { humanize } from "@/modules/operations/operationsRuntimeFormat";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  missingRequired,
  proposalParameters,
  schemaFields,
} from "./entityActionParameters";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";

export function OperationProposal({
  operation,
  entityId,
  entityName,
  fixedValues = {},
  onProposed,
}: {
  operation: EntityOperationType;
  entityId: string;
  entityName: string;
  fixedValues?: Record<string, string>;
  onProposed: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const fields = useMemo(
    () => schemaFields(operation.parameter_schema),
    [operation],
  );
  const [expanded, setExpanded] = useState(false);
  const [values, setValues] = useState<Record<string, string>>(fixedValues);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const propose = async () => {
    const label = operation.display_name || operation.name;
    const approved = await confirm({
      title: defineText("Propose “{value0}”?", { value0: label }),
      description: defineText(
        "{value0} Target: {value1}. The operation will enter the governed review flow before any required approval or execution.",
        { value0: operation.description || "This action", value1: entityName },
      ),
      confirmLabel: i18nT("Propose action"),
    });
    if (!approved) return;
    setBusy(true);
    setProblem(null);
    try {
      await proposeOperationRun(
        operation.id,
        entityId,
        proposalParameters(fields, values),
        [{ kind: "map_selection", entity_id: entityId }],
      );
      setExpanded(false);
      toast.success(
        i18nT("Proposed “{value0}” for {value1}", {
          value0: label,
          value1: entityName,
        }),
      );
      onProposed();
    } catch (error) {
      setProblem(
        error instanceof Error ? error.message : "Could not propose action.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="relative min-w-0 sm:max-w-sm">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          {operation.description ? (
            <p className="line-clamp-2 text-caption leading-4 text-muted-foreground">
              {operation.description}
            </p>
          ) : null}
        </div>
        <Button
          size="sm"
          variant="outline"
          className="h-7 shrink-0 px-2 text-caption"
          onClick={() =>
            fields.length > 0 ? setExpanded((value) => !value) : void propose()
          }
          disabled={busy}
        >
          <IconPlayerPlay className="size-3" />
          {busy
            ? i18nT("Starting…")
            : fields.length > 0
              ? i18nT("Configure")
              : i18nT("Start")}
        </Button>
      </div>
      {expanded ? (
        <div className="absolute bottom-full right-0 z-20 mb-2 max-h-[min(18rem,calc(100vh-8rem))] w-[min(22rem,calc(100vw-2rem))] space-y-2 overflow-y-auto border border-border bg-popover p-3 shadow-lg">
          {fields.map((field) => (
            <label
              key={field.name}
              className="block text-caption text-foreground"
            >
              <span className="mb-1 block">
                {field.label}
                {field.required ? " *" : ""}
              </span>
              {field.type === "boolean" ? (
                <select
                  className="h-8 w-full border border-input bg-background px-2 text-xs"
                  value={values[field.name] ?? "false"}
                  disabled={field.name in fixedValues}
                  onChange={(event) =>
                    setValues((current) => ({
                      ...current,
                      [field.name]: event.target.value,
                    }))
                  }
                >
                  <option value="false">{i18nT("No")}</option>
                  <option value="true">{i18nT("Yes")}</option>
                </select>
              ) : (
                <Input
                  className="h-8 text-xs"
                  type={field.type === "number" ? "number" : "text"}
                  value={values[field.name] ?? field.defaultValue}
                  readOnly={field.name in fixedValues}
                  onChange={(event) =>
                    setValues((current) => ({
                      ...current,
                      [field.name]: event.target.value,
                    }))
                  }
                />
              )}
            </label>
          ))}
          <div className="flex justify-end gap-1.5">
            <Button
              size="sm"
              variant="ghost"
              className="h-7"
              onClick={() => setExpanded(false)}
            >
              {i18nT("Cancel")}
            </Button>
            <Button
              size="sm"
              className="h-7"
              disabled={busy || missingRequired(fields, values)}
              onClick={() => void propose()}
            >
              {i18nT("Propose action")}
            </Button>
          </div>
        </div>
      ) : null}
      {problem ? (
        <p className="mt-1 text-caption text-red-500">{problem}</p>
      ) : null}
    </div>
  );
}

export function ActiveRunRow({
  run,
  onDone,
}: {
  run: OperationRunSummary;
  onDone: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const act = async (kind: "execute" | "cancel") => {
    const operation =
      run.operation_display_name ?? run.operation_name ?? "Operation";
    const target = run.target_entity_name ?? run.target_entity_id;
    const approved = await confirm({
      title:
        kind === "execute"
          ? defineText("Run “{value0}”?", { value0: operation })
          : defineText("Cancel “{value0}”?", { value0: operation }),
      description:
        kind === "execute"
          ? defineText(
              "This will apply the approved operation to {value0} now. Progress and the final result will remain visible in the action history.",
              { value0: target },
            )
          : defineText(
              "This will stop the operation on {value0}. Work already completed may remain recorded.",
              { value0: target },
            ),
      confirmLabel:
        kind === "execute"
          ? defineText("Run action")
          : defineText("Cancel action"),
      ...(kind === "cancel" ? { variant: "destructive" as const } : {}),
    });
    if (!approved) return;
    setBusy(true);
    setProblem(null);
    try {
      if (kind === "execute") warnNotApplied(await executeOperationRun(run.id));
      else await cancelOperationRun(run.id);
      toast.success(
        kind === "execute"
          ? i18nT("Started “{value0}”", { value0: operation })
          : i18nT("Cancelled “{value0}”", { value0: operation }),
      );
      onDone();
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The action failed.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="border border-border bg-muted/15 p-2">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0 text-xs">
          <div className="truncate font-medium">
            {run.operation_display_name ??
              run.operation_name ??
              i18nT("Operation")}
          </div>
          <div className="text-caption text-muted-foreground">
            {humanize(run.status)}
          </div>
          {operationProgress(run) ? (
            <div className="mt-1 text-caption text-muted-foreground">
              {operationProgress(run)}
            </div>
          ) : null}
          {run.cancel_requested_at ? (
            <div className="mt-1 text-caption text-amber-500">
              {i18nT("Cancellation requested")}
            </div>
          ) : null}
        </div>
        <div className="flex shrink-0 gap-1">
          {["approved", "draft"].includes(run.status) ? (
            <Button
              size="sm"
              className="h-7 px-2 text-caption"
              disabled={busy}
              onClick={() => void act("execute")}
            >
              {i18nT("Run")}
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="outline"
            className="h-7 px-2 text-caption"
            disabled={busy || Boolean(run.cancel_requested_at)}
            onClick={() => void act("cancel")}
          >
            <IconX className="size-3" /> {i18nT("Cancel")}
          </Button>
        </div>
      </div>
      {problem ? (
        <p className="mt-1 text-caption text-red-500">{problem}</p>
      ) : null}
    </div>
  );
}

function operationProgress(run: OperationRunSummary): string | null {
  if (run.progress_detail) return run.progress_detail;
  if (run.progress_stage) return humanize(run.progress_stage);
  const result = run.result;
  if (!result || typeof result !== "object") return null;
  if (typeof result.progress_message === "string") {
    return result.progress_message;
  }
  const completed = result.completed_steps;
  const total = result.total_steps;
  return typeof completed === "number" && typeof total === "number" && total > 0
    ? `${completed} of ${total} steps complete`
    : null;
}
