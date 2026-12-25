import { useState } from "react";

import type {
  AdminConnector,
  ManagedPipelineDefinition,
  ManagedPipelineTriggerRead,
} from "@/modules/pipelines/api";
import { StartConditionModal } from "@/modules/pipelines/startConditions/StartConditionModal";
import { WorkflowExternalTriggerDialog } from "./WorkflowExternalTriggerDialog";

export function WorkflowTriggerConfiguration({
  definition,
  selectedTrigger,
  connectorsById,
  visible,
  onClose,
  onDefinitionUpdated,
  onWebhookTestStarted,
}: {
  definition: ManagedPipelineDefinition | null;
  /** A saved condition, or a new one from "Add start condition". */
  selectedTrigger: ManagedPipelineTriggerRead | null;
  connectorsById: Map<string, AdminConnector>;
  visible: boolean;
  onClose: () => void;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  onWebhookTestStarted: () => void;
}) {
  const [webhookOpen, setWebhookOpen] = useState(false);
  // The saved copy wins, so a new condition becomes the saved one once stored.
  const trigger =
    definition?.triggers.find(
      (candidate) => candidate.trigger_key === selectedTrigger?.trigger_key,
    ) ?? selectedTrigger;

  if (!definition || !trigger || !visible) return null;

  return (
    <>
      <StartConditionModal
        key={trigger.trigger_key}
        definition={definition}
        trigger={trigger}
        connectorsById={connectorsById}
        onOpenChange={(open) => {
          if (!open) onClose();
        }}
        onDefinitionUpdated={onDefinitionUpdated}
        onConfigureWebhook={() => setWebhookOpen(true)}
      />
      {trigger.trigger_type === "webhook" ? (
        <WorkflowExternalTriggerDialog
          trigger={trigger}
          open={webhookOpen}
          onOpenChange={setWebhookOpen}
          onTestStarted={onWebhookTestStarted}
        />
      ) : null}
    </>
  );
}
