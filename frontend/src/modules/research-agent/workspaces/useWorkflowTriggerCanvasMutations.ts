import { useCallback } from "react";
import { toast } from "sonner";

import {
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineTriggerSpec,
} from "@/modules/pipelines/api";
import {
  isTriggerCanvasNodeKey,
  setTriggerCanvasPosition,
  changeTriggerTarget,
} from "@/modules/pipelines/startConditions/triggerSpecs";
import { useI18n } from "@/lib/i18n";

export function useWorkflowTriggerCanvasMutations({
  definition,
  definitionId,
  onDefinitionUpdated,
}: {
  definition: ManagedPipelineDefinition | null;
  definitionId: string | null;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const saveTriggers = useCallback(
    (
      triggers: ManagedPipelineTriggerSpec[],
      errorMessage: string,
    ) => {
      if (!definitionId) return;
      void updateManagedPipelineDefinition(definitionId, { triggers })
        .then(onDefinitionUpdated)
        .catch((exc) =>
          toast.error(exc instanceof Error ? exc.message : errorMessage),
        );
    },
    [definitionId, onDefinitionUpdated],
  );

  const moveTriggerNode = useCallback(
    (nodeKey: string, position: { x: number; y: number }): boolean => {
      if (!isTriggerCanvasNodeKey(nodeKey)) return false;
      if (!definition) return true;
      try {
        saveTriggers(
          setTriggerCanvasPosition(definition.triggers, nodeKey, position),
          "Failed to save trigger position",
        );
      } catch (exc) {
        toast.error(
          exc instanceof Error
            ? exc.message
            : i18nT("Failed to move trigger node"),
        );
      }
      return true;
    },
    [definition, i18nT, saveTriggers],
  );

  const connectTriggerNode = useCallback(
    (sourceNodeKey: string, targetNodeKey: string): boolean => {
      if (!isTriggerCanvasNodeKey(sourceNodeKey)) return false;
      if (!definition) return true;
      try {
        saveTriggers(
          changeTriggerTarget(
            definition.triggers,
            definition.nodes,
            sourceNodeKey,
            targetNodeKey,
            true,
          ),
          "Failed to save trigger edge",
        );
      } catch (exc) {
        toast.error(
          exc instanceof Error
            ? exc.message
            : i18nT("Failed to connect trigger"),
        );
      }
      return true;
    },
    [definition, i18nT, saveTriggers],
  );

  const disconnectTriggerNode = useCallback(
    (sourceNodeKey: string, targetNodeKey: string): boolean => {
      if (!isTriggerCanvasNodeKey(sourceNodeKey)) return false;
      if (!definition) return true;
      try {
        saveTriggers(
          changeTriggerTarget(
            definition.triggers,
            definition.nodes,
            sourceNodeKey,
            targetNodeKey,
            false,
          ),
          "Failed to remove trigger edge",
        );
      } catch (exc) {
        toast.error(
          exc instanceof Error
            ? exc.message
            : i18nT("Failed to disconnect trigger"),
        );
      }
      return true;
    },
    [definition, i18nT, saveTriggers],
  );

  return { connectTriggerNode, disconnectTriggerNode, moveTriggerNode };
}
