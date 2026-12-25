import { IconClockPlay, IconLoader2, IconPlayerPause } from "@tabler/icons-react";
import { useState } from "react";
import { toast } from "sonner";

import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  setManagedPipelineTriggersEnabled,
  type ManagedPipelineDefinition,
} from "@/modules/pipelines/api";

import { WorkflowScheduleComputeEstimate } from "./WorkflowScheduleComputeEstimate";

/** Pause or resume a pipeline's schedules and event triggers. */
export function WorkflowTriggersToggle({
  definition,
  onDefinitionUpdated,
}: {
  definition: ManagedPipelineDefinition | null;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const [toggling, setToggling] = useState(false);

  async function toggle() {
    if (!definition) return;
    const next = !definition.triggers_enabled;
    setToggling(true);
    try {
      onDefinitionUpdated(await setManagedPipelineTriggersEnabled(definition.id, next));
      toast.success(
        next
          ? i18nT("Automatic triggers enabled")
          : i18nT("Automatic triggers paused"),
      );
    } catch (exc) {
      toast.error(
        exc instanceof Error ? exc.message : i18nT("Failed to change trigger state"),
      );
    } finally {
      setToggling(false);
    }
  }

  return (
    <span className="inline-flex min-w-0 items-center gap-1">
      <CompactIconButton
        label={
          definition?.triggers_enabled
            ? defineSourceText("Pause automatic triggers")
            : defineSourceText("Resume automatic triggers")
        }
        tooltip={
          definition?.triggers_enabled
            ? defineSourceText("Pause automatic triggers. Manual runs still work.")
            : defineSourceText("Let this pipeline's schedules and event triggers fire again.")
        }
        variant="outline"
        onClick={() => void toggle()}
        disabled={toggling || !definition}
      >
        {toggling ? (
          <IconLoader2 className="h-4 w-4 animate-spin" />
        ) : definition?.triggers_enabled ? (
          <IconPlayerPause className="h-4 w-4" />
        ) : (
          <IconClockPlay className="h-4 w-4" />
        )}
      </CompactIconButton>
      {definition ? (
        <WorkflowScheduleComputeEstimate
          definitionId={definition.id}
          definitionUpdatedAt={definition.updated_at}
        />
      ) : null}
    </span>
  );
}
