import { useMemo, useState } from "react";
import { OperationsRulesTable } from "@/modules/operations/OperationsRulesTable";
import type { OperationalRule } from "@/modules/operations/operationalRulesApi";
import type { StudioSectionProps } from "./api";
import { ErrorNote } from "./ui";
import { useOperationalModel } from "./useOperationalModel";
import { RuleSetupDialog } from "./RuleSetupDialog";

/** Operational automations: triggers that invoke an action for one object. */
export function AutomationsSection({
  projectId,
  workspaceId,
  refreshToken,
  requestRefresh,
  navigatePayload,
}: StudioSectionProps) {
  const { rules, rulesLoading, rulesError, workbench, entityTypes } = useOperationalModel(
    workspaceId,
    projectId,
    refreshToken,
  );
  const [edited, setEdited] = useState<Record<string, OperationalRule>>({});
  const [editingRule, setEditingRule] = useState<OperationalRule | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const actionNames = useMemo(
    () =>
      Object.fromEntries(
        workbench.actions.map((action) => [action.id, action.display_name]),
      ),
    [workbench.actions],
  );

  if (rulesError) return <ErrorNote message={rulesError} />;

  return (
    <>
      <OperationsRulesTable
        rules={rules.map((rule) => edited[rule.id] ?? rule)}
        loading={rulesLoading}
        error={null}
        onRuleChanged={(updated) =>
          setEdited((current) => ({ ...current, [updated.id]: updated }))
        }
        onNewRule={() => {
          setEditingRule(null);
          setDialogOpen(true);
        }}
        onEditRule={(rule) => {
          setEditingRule(rule);
          setDialogOpen(true);
        }}
        selectedRuleId={navigatePayload?.ruleId}
        actionNames={actionNames}
        entityTypes={entityTypes}
      />
      <RuleSetupDialog
        open={dialogOpen}
        projectId={projectId}
        actions={workbench.actions}
        entityTypes={entityTypes}
        rule={editingRule}
        onOpenChange={setDialogOpen}
        onSaved={(saved) => {
          setEdited((current) => ({ ...current, [saved.id]: saved }));
          requestRefresh();
        }}
      />
    </>
  );
}
