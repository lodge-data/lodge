import { useEditorSession } from "@/hooks/useEditorSession";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { useI18n } from "@/lib/i18n";
import { slugifyName } from "@/modules/admin/entityTypes/actionSummaries";
import {
  operationFormFromSummary,
  operationPayloadFromForm,
} from "@/modules/admin/entityTypes/operationFormUtils";
import {
  EMPTY_OPERATION_FORM,
  type EntityType,
  type OperationFormState,
  type OperationTypeSummary,
} from "@/modules/admin/entityTypes/types";
import type { ActionNode } from "@/modules/operations/types";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import {
  ActionAvailabilityStep,
  ActionEffectsStep,
  ActionIdentityStep,
  ActionInputsStep,
  StatelessAvailabilityStep,
} from "./ActionSetupSteps";
import {
  approvalConfigurationError,
  approverRoleSummary,
  hasReviewer,
  reviewsAgentOutput,
  type ApproverRole,
} from "./ActionApprovalModel";
import { ActionExecutionStep } from "./ActionExecutionStep";
import { useProjectConnections } from "@/modules/connections/useProjectConnections";
import {
  adapterConfigurationError,
  adapterConfigurationSummary,
  adapterLabel,
} from "./ActionExecutionAdapterModel";

const ACTION_STEPS = [
  "Choose the object this action belongs to",
  "Name the action",
  "Choose when it is available",
  "Choose what the operator provides",
  "Choose what Lodge changes",
  "Choose execution and approval",
  "Review before saving",
] as const;

function actionSummary(action: ActionNode): OperationTypeSummary {
  return {
    ...action,
    approval_policy: action.approval_policy ?? {},
    adapter_config: action.adapter_config ?? {},
    effect_schema: action.effect_schema ?? {},
  };
}

export function ActionSetupDialog({
  open,
  projectId,
  entityTypes,
  action,
  onOpenChange,
  onSaved,
  onConfigureType,
}: {
  open: boolean;
  projectId: string;
  entityTypes: EntityType[];
  action: ActionNode | null;
  onOpenChange: (open: boolean) => void;
  onSaved: (action: ActionNode) => void;
  onConfigureType: (typeName?: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [targetName, setTargetName] = useState("");
  const [form, setForm] = useState<OperationFormState>(EMPTY_OPERATION_FORM);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [approverRoles, setApproverRoles] = useState<ApproverRole[]>([]);
  const [nameTouched, setNameTouched] = useState(false);

  // Workflow objects first, then world records (parts, vendors, people),
  // whose actions change properties and links without a state lifecycle.
  const targetTypes = useMemo(
    () => [
      ...entityTypes.filter((type) => type.stratum === "operational"),
      ...entityTypes.filter((type) => type.stratum === "world"),
    ],
    [entityTypes],
  );
  const readyTypes = useMemo(
    () => targetTypes.filter(isReadyActionTarget),
    [targetTypes],
  );
  const target = entityTypes.find((type) => type.name === targetName) ?? null;
  const editing = action ? actionSummary(action) : null;

  useEditorSession(open, JSON.stringify([projectId, action?.id]), () => {
    setStep(action ? 1 : 0);
    setTargetName(action?.target_entity_type ?? readyTypes[0]?.name ?? "");
    setForm(
      action
        ? operationFormFromSummary(actionSummary(action))
        : { ...EMPTY_OPERATION_FORM },
    );
    setNameTouched(Boolean(action));
    setError(null);
  });

  useEffect(() => {
    if (!open) return;
    let active = true;
    apiFetch<ApproverRole[]>(
      `/ontology/operation-approver-roles?project_id=${encodeURIComponent(projectId)}`,
    )
      .then((result) => {
        if (active) setApproverRoles(result);
      })
      .catch(() => {
        if (active) setApproverRoles([]);
      });
    return () => {
      active = false;
    };
  }, [open, projectId]);

  async function save() {
    if (!target) return;
    const approvalError = approvalConfigurationError(form);
    if (approvalError) {
      setError(approvalError);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      // A world record has no states, so its action can neither require nor set one.
      const payload = operationPayloadFromForm(
        target.stratum === "world"
          ? { ...form, allowedStates: [], resultingState: "" }
          : form,
        target.name,
        projectId,
      );
      const saved = await apiFetch<ActionNode>(
        action
          ? `/ontology/operation-types/${action.id}`
          : "/ontology/operation-types",
        {
          method: action ? "PATCH" : "POST",
          body: JSON.stringify(
            action
              ? Object.fromEntries(
                  Object.entries(payload).filter(
                    ([key]) => key !== "project_id" && key !== "name",
                  ),
                )
              : payload,
          ),
        },
      );
      toast.success(action ? "Action setup saved" : "Action type created");
      onSaved(saved);
      onOpenChange(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Action setup failed");
    } finally {
      setSaving(false);
    }
  }

  const states = useMemo(
    () =>
      (target?.operational_config.states ?? []).map((state) =>
        typeof state === "string"
          ? { name: state, display_name: state }
          : state,
      ),
    [target],
  );
  const inputsReady = form.inputs.every(
    (input) => Boolean(input.name.trim()) && Boolean(input.label.trim()),
  );
  const canContinue =
    step === 0
      ? Boolean(target)
      : step === 1
        ? Boolean(form.display_name.trim()) && Boolean(form.name.trim())
        : step === 3
          ? inputsReady
          : step === 5
            ? !adapterConfigurationError(form) &&
              !approvalConfigurationError(form)
            : Boolean(target);

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={action ? "Edit action setup" : "New action type"}
      steps={ACTION_STEPS}
      step={step}
      busy={saving}
      error={error}
      canContinue={canContinue}
      onBack={() => {
        if (action && step === 1) {
          onOpenChange(false);
          return;
        }
        setStep((current) => current - 1);
      }}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => void save()}
      submitLabel="Save action"
      className="sm:max-w-4xl"
    >
      {step === 0 ? (
        <div className="space-y-4">
          <h3 className="text-base font-semibold">
            What kind of object can run this action?
          </h3>
          <div className="divide-y divide-border border border-border">
            {targetTypes.map((type) => {
              const ready = isReadyActionTarget(type);
              return (
                <div key={type.name} className="flex items-center gap-3 p-3">
                  <label className="flex min-w-0 flex-1 cursor-pointer gap-3">
                    <input
                      type="radio"
                      name="action-target"
                      className="mt-1"
                      disabled={!ready}
                      checked={targetName === type.name}
                      onChange={() => setTargetName(type.name)}
                    />
                    <span className="min-w-0">
                      <span className="block truncate text-sm font-medium">
                        {type.display_name}
                      </span>
                      <span className="block text-xs text-muted-foreground">
                        {targetSubtitle(type, ready, i18nT)}
                      </span>
                    </span>
                  </label>
                  {!ready ? (
                    <button
                      type="button"
                      className="shrink-0 text-xs font-medium text-primary hover:underline"
                      onClick={() => {
                        onOpenChange(false);
                        onConfigureType(type.name);
                      }}
                    >
                      Configure
                    </button>
                  ) : null}
                </div>
              );
            })}
            {!targetTypes.length ? (
              <div className="p-4 text-center text-sm text-muted-foreground">
                <p>{i18nT("No object types exist yet.")}</p>
                <button
                  type="button"
                  className="mt-2 font-medium text-primary hover:underline"
                  onClick={() => {
                    onOpenChange(false);
                    onConfigureType();
                  }}
                >
                  Create one in Schema
                </button>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
      {step === 1 && target ? (
        <ActionIdentityStep
          form={form}
          editing={Boolean(editing)}
          onDisplayNameChange={(display_name) =>
            setForm((current) => ({
              ...current,
              display_name,
              ...(!editing && !nameTouched
                ? { name: slugifyName(display_name) }
                : {}),
            }))
          }
          onStableNameChange={(name) => {
            setNameTouched(true);
            setForm((current) => ({ ...current, name }));
          }}
        />
      ) : null}
      {step === 2 && target ? (
        target.stratum === "world" ? (
          <StatelessAvailabilityStep typeName={target.display_name} />
        ) : (
          <ActionAvailabilityStep
            form={form}
            onFormChange={setForm}
            states={states}
          />
        )
      ) : null}
      {step === 3 && target ? (
        <ActionInputsStep form={form} onFormChange={setForm} />
      ) : null}
      {step === 4 && target ? (
        <ActionEffectsStep
          form={form}
          onFormChange={setForm}
          entityTypes={entityTypes}
          target={target}
        />
      ) : null}
      {step === 5 && target ? (
        <ActionExecutionStep
          projectId={projectId}
          operationTypeId={action?.id}
          entityTypes={entityTypes}
          form={form}
          onFormChange={setForm}
        />
      ) : null}
      {step === 6 && target ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">Review the action type</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              It remains editable in the Actions workbench after saving.
            </p>
          </div>
          <dl className="divide-y divide-border border border-border text-sm">
            <Summary label="Action" value={form.display_name || form.name} />
            <Summary label="Object" value={target.display_name} />
            <Summary
              label="Available from"
              value={
                target.stratum === "world"
                  ? `Every ${target.display_name} (no workflow states)`
                  : form.allowedStates.join(", ") || "Any state"
              }
            />
            <Summary
              label="Moves to"
              value={form.resultingState || "No state change"}
            />
            <Summary
              label="Inputs"
              value={`${form.inputs.length} configured`}
            />
            <Summary
              label="Effects"
              value={`${form.effects.length} configured`}
            />
            <Summary
              label="Approval"
              value={
                form.requiresApproval
                  ? "Required"
                  : form.allowAutoExecute
                    ? "May run automatically"
                    : "Not required"
              }
            />
            <Summary
              label="Execution"
              value={adapterLabel(form.executionAdapter)}
            />
            {form.executionAdapter === "agent_task" && (
              <Summary
                label={i18nT("Agent result")}
                value={
                  reviewsAgentOutput(form)
                    ? i18nT("Reviewed before it is written")
                    : i18nT("Written when the agent reports")
                }
              />
            )}
            {hasReviewer(form) && (
              <>
                <Summary
                  label={i18nT("Approvers")}
                  value={approverRoleSummary(approverRoles, form)}
                />
                <Summary
                  label={i18nT("Self-approval")}
                  value={
                    form.approvalPolicy.allow_self_approval === false
                      ? i18nT("Not allowed")
                      : i18nT("Allowed")
                  }
                />
              </>
            )}
            {form.executionAdapter === "connector_write" ? (
              <ConnectorWriteSummary form={form} projectId={projectId} />
            ) : (
              <Summary
                label="Execution setup"
                value={adapterConfigurationSummary(form)}
              />
            )}
          </dl>
        </div>
      ) : null}
    </ConfigurationWalkthrough>
  );
}

/** Names the connected app by its catalog name, read only once the review step shows. */
function ConnectorWriteSummary({
  form,
  projectId,
}: {
  form: OperationFormState;
  projectId: string;
}) {
  const { data } = useProjectConnections(projectId);
  const config = form.adapterConfig;
  const recordLabel = data?.types
    .find((spec) => spec.connector_type === config.connector_type)
    ?.write_record_types.find((kind) => kind.name === config.record_type)?.label;
  return (
    <Summary
      label="Execution setup"
      value={adapterConfigurationSummary(form, data?.typeNames, recordLabel)}
    />
  );
}

function Summary({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-3 px-3 py-2.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  );
}

/** How the target picker describes a type: its state count, or why it has none. */
function targetSubtitle(
  type: { stratum: string; operational_config?: { states?: unknown[] } | null },
  ready: boolean,
  i18nT: (source: string) => string,
): string {
  if (type.stratum === "world") return i18nT("Record with no workflow states");
  return ready
    ? `${type.operational_config?.states?.length ?? 0} workflow states`
    : "Workflow setup required";
}

/** A world type is always ready; an operational one once it declares states. */
function isReadyActionTarget(type: {
  stratum: string;
  operational_config?: { enabled?: boolean; states?: unknown[] } | null;
}): boolean {
  if (type.stratum === "world") return true;
  return Boolean(
    type.operational_config?.enabled &&
    (type.operational_config.states?.length ?? 0) > 0,
  );
}
