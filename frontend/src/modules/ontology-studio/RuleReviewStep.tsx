import {
  entityTypeDisplayName,
  type OperationalRule,
  type OperationalRuleWrite,
} from "@/modules/operations/operationalRulesApi";
import type { ActionNode } from "@/modules/operations/types";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import { actionInputDefinitions } from "./RuleBindingModel";
import {
  reviewArmedStateMessage,
  reviewInputRowValue,
  triggerClause,
} from "./RuleSetupDialogModel";

export function RuleReviewStep({
  draft,
  rule,
  action,
  actions,
  entityTypes,
}: {
  draft: OperationalRuleWrite;
  rule: OperationalRule | null;
  action: ActionNode | null;
  actions: ActionNode[];
  entityTypes: EntityType[];
}) {
  const actionInputs = actionInputDefinitions(action?.parameter_schema);
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold">Review the automation</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {reviewArmedStateMessage(rule)}
        </p>
      </div>
      <dl className="divide-y divide-border border border-border text-sm">
        <Summary label="Automation" value={draft.name} />
        <Summary label="Action" value={action?.display_name ?? ""} />
        <Summary
          label="Object"
          value={entityTypeDisplayName(entityTypes, draft.entity_type)}
        />
        <Summary
          label="Trigger"
          value={triggerClause(draft, actions, entityTypes)}
        />
        <Summary
          label="Behavior"
          value={
            draft.effect_kind === "execute_operation"
              ? "Run automatically if policy permits"
              : "Create a proposal for review"
          }
        />
        {actionInputs.map((input) => {
          const value = reviewInputRowValue(
            input,
            draft.parameter_bindings[input.name],
          );
          if (value === null) return null;
          return (
            <Summary
              key={input.name}
              label={`Input · ${input.label}`}
              value={value}
            />
          );
        })}
        <Summary label="Severity" value={draft.severity ?? "warning"} />
        <Summary
          label="Armed state"
          value={
            rule
              ? rule.enabled
                ? "Armed"
                : "Off"
              : "Off (arm it from the Automations list after saving)"
          }
        />
      </dl>
    </div>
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
