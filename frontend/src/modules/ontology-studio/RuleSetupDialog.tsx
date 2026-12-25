import { useEditorSession } from "@/hooks/useEditorSession";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { Input } from "@/components/ui/input";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import {
  entityTypeDisplayName,
  saveOperationalRule,
  type OperationalRule,
  type OperationalRuleWrite,
} from "@/modules/operations/operationalRulesApi";
import type { ActionNode } from "@/modules/operations/types";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import { AutomationInputBindings } from "./RuleBindingFields";
import {
  actionInputDefinitions,
  requiredBindingsComplete,
  type BindingSource,
} from "./RuleBindingModel";
import { PropertyTriggerField } from "./RulePropertyTriggerField";
import {
  initialDraft,
  RULE_STEPS,
  triggerKindFor,
  triggersFor,
  triggerStepHeading,
  triggerStepSaveCaption,
  triggerStepSentence,
  watchableActions,
} from "./RuleSetupDialogModel";
import { RuleReviewStep } from "./RuleReviewStep";
import { entityPropertyOptions } from "./schemaSelectionOptions";
export function RuleSetupDialog({
  open,
  projectId,
  actions,
  entityTypes,
  rule,
  onOpenChange,
  onSaved,
}: {
  open: boolean;
  projectId: string;
  actions: ActionNode[];
  entityTypes: EntityType[];
  rule: OperationalRule | null;
  onOpenChange: (open: boolean) => void;
  onSaved: (rule: OperationalRule) => void;
}) {
  const [step, setStep] = useState(0);
  const [draft, setDraft] = useState<OperationalRuleWrite>(() =>
    initialDraft(rule, actions[0] ?? null),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const action =
    actions.find((item) => item.id === draft.operation_type_id) ?? null;
  const states = useMemo(() => {
    const actionStates = action?.allowed_source_states ?? [];
    return [
      ...new Set([...actionStates, action?.resulting_state ?? ""]),
    ].filter(Boolean);
  }, [action]);
  const actionInputs = useMemo(
    () => actionInputDefinitions(action?.parameter_schema),
    [action],
  );
  const targetType =
    entityTypes.find((item) => item.name === action?.target_entity_type) ??
    null;
  const targetProperties = useMemo(
    () => entityPropertyOptions(targetType),
    [targetType],
  );
  useEditorSession(open, JSON.stringify([projectId, rule?.id]), () => {
    setStep(0);
    const firstAction = actions[0] ?? null;
    setDraft(
      initialDraft(
        rule,
        firstAction,
        entityTypes.find((item) => item.name === firstAction?.target_entity_type) ??
          null,
      ),
    );
    setError(null);
  });

  function chooseAction(actionId: string) {
    const selected = actions.find((item) => item.id === actionId);
    const entityType = selected?.target_entity_type ?? "";
    const nextType = entityTypes.find((item) => item.name === entityType) ?? null;
    setDraft((current) => ({
      ...current,
      operation_type_id: actionId,
      entity_type: entityType,
      trigger_kind: triggerKindFor(current.trigger_kind, nextType),
      // A state, property, or watched action belongs to one object type;
      // carried over to another type it would never match an event.
      trigger_config:
        entityType === current.entity_type ? current.trigger_config : {},
      parameter_bindings: {},
    }));
  }

  function updateTrigger(key: string, value: unknown) {
    setDraft((current) => {
      const next = { ...current.trigger_config };
      // "Any" choices clear the key: the dispatcher treats a present empty
      // string as a filter that never matches, and only an absent key as any.
      if (value === "" || value === null || value === undefined) {
        delete next[key];
      } else {
        next[key] = value;
      }
      return { ...current, trigger_config: next };
    });
  }

  function updateBinding(name: string, source: BindingSource, value: string) {
    setDraft((current) => ({
      ...current,
      parameter_bindings: {
        ...current.parameter_bindings,
        [name]: { [source]: value },
      },
    }));
  }

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const saved = await saveOperationalRule(
        projectId,
        rule?.id ?? null,
        draft,
      );
      toast.success(
        rule ? "Automation setup saved" : "Automation created off by default",
      );
      onSaved(saved);
      onOpenChange(false);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Automation setup failed",
      );
    } finally {
      setSaving(false);
    }
  }

  const triggerReady =
    draft.trigger_kind === "state_entered"
      ? Boolean(draft.trigger_config.state)
      : draft.trigger_kind === "state_dwell"
        ? Boolean(
            draft.trigger_config.state &&
            draft.trigger_config.threshold_seconds,
          )
        : draft.trigger_kind === "schedule"
          ? Boolean(draft.trigger_config.schedule)
          : true;
  const bindingsReady = requiredBindingsComplete(
    actionInputs,
    draft.parameter_bindings,
  );

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={rule ? "Edit automation" : "New automation"}
      steps={RULE_STEPS}
      step={step}
      busy={saving}
      error={error}
      canContinue={
        !(
          (step === 0 && (!action || !draft.name.trim())) ||
          (step === 1 && !triggerReady) ||
          (step === 2 && !bindingsReady)
        )
      }
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => void save()}
      submitLabel="Save automation"
    >
      {step === 0 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              Which action should this automation run?
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              The automation always evaluates one object at a time.
            </p>
          </div>
          <div className="divide-y divide-border border border-border">
            {actions.map((item) => (
              <label
                key={item.id}
                className="flex cursor-pointer gap-3 p-3 hover:bg-muted/40"
              >
                <input
                  className="mt-1"
                  type="radio"
                  checked={draft.operation_type_id === item.id}
                  onChange={() => chooseAction(item.id)}
                />
                <span>
                  <span className="block text-sm font-medium">
                    {item.display_name}
                  </span>
                  <span className="block text-xs text-muted-foreground">
                    {entityTypeDisplayName(
                      entityTypes,
                      item.target_entity_type,
                    )}
                  </span>
                </span>
              </label>
            ))}
          </div>
          <label className="block text-xs font-medium">
            Automation name
            <Input
              className="mt-1 h-9"
              value={draft.name}
              placeholder="Escalate overdue case"
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  name: event.target.value,
                }))
              }
            />
          </label>
        </div>
      ) : null}
      {step === 1 ? (
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold">
              {triggerStepHeading(action)}
            </h3>
            <p
              className="mt-2 border border-border bg-muted/30 px-3 py-2 text-sm font-medium"
              data-testid="rule-trigger-sentence"
            >
              {triggerStepSentence(draft, actions, entityTypes)}
            </p>
            <p className="mt-2 text-sm text-muted-foreground">
              {triggerStepSaveCaption(rule)}
            </p>
          </div>
          <div className="grid gap-2">
            {triggersFor(targetType).map(([value, label]) => (
              <label
                key={value}
                className="flex cursor-pointer gap-3 border border-border p-3"
              >
                <input
                  className="mt-1"
                  type="radio"
                  checked={draft.trigger_kind === value}
                  onChange={() =>
                    setDraft((current) => ({
                      ...current,
                      trigger_kind: value,
                      trigger_config: {},
                    }))
                  }
                />
                <span className="text-sm font-medium">{label}</span>
              </label>
            ))}
          </div>
          {draft.trigger_kind === "state_entered" ||
          draft.trigger_kind === "state_dwell" ? (
            <label className="block text-xs font-medium">
              State
              <select
                className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
                value={String(draft.trigger_config.state ?? "")}
                onChange={(event) => updateTrigger("state", event.target.value)}
              >
                <option value="">Choose a state</option>
                {states.map((state) => (
                  <option key={state} value={state}>
                    {state}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {draft.trigger_kind === "state_dwell" ? (
            <label className="block text-xs font-medium">
              Wait time in minutes
              <Input
                className="mt-1 h-9"
                type="number"
                min={1}
                value={
                  Number(draft.trigger_config.threshold_seconds ?? 0) / 60 || ""
                }
                onChange={(event) =>
                  updateTrigger(
                    "threshold_seconds",
                    Math.max(60, Number(event.target.value) * 60),
                  )
                }
              />
            </label>
          ) : null}
          {draft.trigger_kind === "property_changed" ? (
            <PropertyTriggerField
              properties={targetProperties}
              value={String(draft.trigger_config.property ?? "")}
              onChange={(value) => updateTrigger("property", value)}
            />
          ) : null}
          {draft.trigger_kind === "operation_outcome" ? (
            <label className="block text-xs font-medium">
              Action that finishes
              <select
                className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
                value={String(draft.trigger_config.operation_type_id ?? "")}
                onChange={(event) =>
                  updateTrigger("operation_type_id", event.target.value)
                }
              >
                <option value="">Any action on this object</option>
                {watchableActions(
                  actions,
                  draft.entity_type,
                  typeof draft.trigger_config.operation_type_id === "string"
                    ? draft.trigger_config.operation_type_id
                    : null,
                ).map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.display_name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {draft.trigger_kind === "operation_outcome" ? (
            <label className="block text-xs font-medium">
              Outcome
              <select
                className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
                value={String(draft.trigger_config.outcome ?? "")}
                onChange={(event) =>
                  updateTrigger("outcome", event.target.value)
                }
              >
                <option value="">Any outcome</option>
                <option value="succeeded">Succeeded</option>
                <option value="failed">Failed</option>
                <option value="cancelled">Cancelled</option>
              </select>
            </label>
          ) : null}
          {draft.trigger_kind === "schedule" ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="text-xs font-medium">
                Cron schedule
                <Input
                  className="mt-1 h-9"
                  value={String(draft.trigger_config.schedule ?? "")}
                  placeholder="0 9 * * 1-5"
                  onChange={(event) =>
                    updateTrigger("schedule", event.target.value)
                  }
                />
              </label>
              <label className="text-xs font-medium">
                Timezone
                <Input
                  className="mt-1 h-9"
                  value={String(draft.trigger_config.timezone ?? "UTC")}
                  onChange={(event) =>
                    updateTrigger("timezone", event.target.value)
                  }
                />
              </label>
            </div>
          ) : null}
        </div>
      ) : null}
      {step === 2 ? (
        <div className="space-y-5">
          <div>
            <h3 className="text-base font-semibold">
              What should the action receive?
            </h3>
            <p className="mt-1 text-sm text-muted-foreground">
              For each action input, choose where its value should come from.
            </p>
          </div>
          <AutomationInputBindings
            inputs={actionInputs}
            bindings={draft.parameter_bindings}
            targetType={targetType}
            triggerKind={draft.trigger_kind}
            onChange={updateBinding}
          />
          <div className="grid gap-3 border-t border-border pt-4 sm:grid-cols-2">
            <label className="text-xs font-medium">
              When triggered
              <select
                className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
                value={draft.effect_kind}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    effect_kind: event.target.value,
                  }))
                }
              >
                <option value="propose_operation">
                  Create a proposal for review
                </option>
                <option value="execute_operation">
                  Run automatically if policy permits
                </option>
              </select>
            </label>
            <label className="text-xs font-medium">
              Severity
              <select
                className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
                value={draft.severity}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    severity: event.target.value,
                  }))
                }
              >
                <option value="info">Info</option>
                <option value="warning">Warning</option>
                <option value="critical">Critical</option>
              </select>
            </label>
          </div>
        </div>
      ) : null}
      {step === 3 ? (
        <RuleReviewStep
          draft={draft}
          rule={rule}
          action={action}
          actions={actions}
          entityTypes={entityTypes}
        />
      ) : null}
    </ConfigurationWalkthrough>
  );
}
