import { useState } from "react";
import { OperationsActionsTable } from "@/modules/operations/OperationsActionsTable";
import type { ActionNode } from "@/modules/operations/types";
import type { StudioSectionProps } from "./api";
import { ErrorNote, SkeletonRows } from "./ui";
import { useOperationalModel } from "./useOperationalModel";
import { ActionSetupDialog } from "./ActionSetupDialog";

/**
 * Action types: what an operator or a rule can DO to an object of a given
 * type, and the graph writes that follow.
 *
 * Foundry keeps action types in Ontology Manager beside object and link
 * types. They lived in a separate workspace here until that workspace was
 * retired into this one.
 */
export function ActionsSection({
  projectId,
  workspaceId,
  refreshToken,
  navigatePayload,
  onNavigate,
  requestRefresh,
}: StudioSectionProps) {
  const { workbench, entityTypes, loading, error } = useOperationalModel(
    workspaceId,
    projectId,
    refreshToken,
  );
  const [editingAction, setEditingAction] = useState<ActionNode | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);

  if (error) return <ErrorNote message={error} />;
  if (loading && workbench.actions.length === 0) return <SkeletonRows />;

  return (
    <>
      <OperationsActionsTable
        objects={workbench.objects}
        actions={workbench.actions}
        targets={workbench.targets}
        selectedActionName={navigatePayload?.actionType ?? null}
        onEditAction={(action) => {
          setEditingAction(action);
          setDialogOpen(true);
        }}
        onNewAction={() => {
          setEditingAction(null);
          setDialogOpen(true);
        }}
      />
      <ActionSetupDialog
        open={dialogOpen}
        projectId={projectId}
        entityTypes={entityTypes}
        action={editingAction}
        onOpenChange={setDialogOpen}
        onConfigureType={(typeName) =>
          onNavigate("schema", {
            tab: "entity-types",
            entityType: typeName,
          })
        }
        onSaved={(saved) => {
          requestRefresh();
          onNavigate("actions", { actionType: saved.name });
        }}
      />
    </>
  );
}
