import { IconAlertTriangle } from "@tabler/icons-react";
import { useEffect, useState } from "react";

import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { libraryApi, type FolderOut } from "@/modules/library/api";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";

import {
  pipelineNodeToSpec,
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
} from "../api";
import {
  getPipelineOutputDestination,
  type StepOutputDestination,
} from "../pipelineOutputFolderApi";
import { InspectorSection } from "./Inspector";
import { STEP_OUTPUT_FOLDER_KEY } from "./inspectorConfigFields";

interface StepPlacement {
  destination: StepOutputDestination;
  folder: FolderOut;
}

/**
 * Where this step's new outputs land, with a picker to send them to another
 * folder. Steps that create no outputs are absent from the server's list and
 * render nothing.
 */
export function StepOutputFolderSection({
  definition,
  node,
  onDefinitionUpdated,
}: {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const [placement, setPlacement] = useState<StepPlacement | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const definitionId = definition.id;
  const projectId = definition.project_id;
  const nodeKey = node.node_key;
  const savedStepFolder = stepFolderId(node.config);

  useEffect(() => {
    let active = true;
    setError("");
    void (async () => {
      try {
        const destination = await getPipelineOutputDestination(definitionId);
        const step = destination.steps.find(
          (candidate) => candidate.node_key === nodeKey,
        );
        const folder = step
          ? await libraryApi.folder(projectId, step.folder_id ?? "root")
          : null;
        if (!active) return;
        setPlacement(step && folder ? { destination: step, folder } : null);
      } catch (cause) {
        if (active) {
          setError(extractErrorMessage(cause, i18nT("Something went wrong")));
        }
      }
    })();
    return () => {
      active = false;
    };
    // Reload when either saved folder changes: both decide where outputs land.
  }, [
    definitionId,
    projectId,
    nodeKey,
    savedStepFolder,
    definition.output_folder_id,
    i18nT,
  ]);

  async function save(folderId: string | null) {
    setSaving(true);
    try {
      const nodeSpecs = definition.nodes.map(pipelineNodeToSpec);
      const target = nodeSpecs.find(
        (candidate) => candidate.node_key === nodeKey,
      );
      if (!target) {
        throw new Error(defineSourceText("Pipeline step was not found"));
      }
      const config = { ...(target.config ?? {}) };
      if (folderId === null) {
        delete config[STEP_OUTPUT_FOLDER_KEY];
      } else {
        config[STEP_OUTPUT_FOLDER_KEY] = folderId;
      }
      target.config = config;
      onDefinitionUpdated(
        await updateManagedPipelineDefinition(definitionId, {
          nodes: nodeSpecs,
        }),
      );
    } finally {
      setSaving(false);
    }
  }

  async function revertToPipelineFolder() {
    setError("");
    try {
      await save(null);
    } catch (cause) {
      setError(extractErrorMessage(cause, i18nT("Something went wrong")));
    }
  }

  // Nothing shows until the server answers, and never for a step that
  // creates no outputs.
  if (!placement && !error) return null;
  const destination = placement?.destination ?? null;
  return (
    <InspectorSection>
      <div data-testid="step-output-folder" className="space-y-2">
        <CreateDestinationField
          projectId={projectId}
          label={i18nT("Saves to")}
          sharedOnly
          disabled={saving}
          destination={{
            folder: placement?.folder ?? null,
            error,
            // A rejection keeps the picker open with the server's reason.
            setFolder: (folder) => save(folder.id),
          }}
        />
        {destination?.chosen_unavailable ? (
          <p
            role="status"
            className="flex items-start gap-2 text-xs text-amber-700 dark:text-amber-300"
          >
            <IconAlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {i18nT(
              "The folder chosen for this step is in the trash or private, so its outputs go where the pipeline's do. Choose another folder to change it.",
            )}
          </p>
        ) : destination?.inherited ? (
          <p className="text-xs text-muted-foreground">
            {i18nT("Same as the pipeline")}
          </p>
        ) : null}
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "New outputs go here. Outputs this step already made stay where they are.",
          )}
        </p>
        {destination?.output_folder_id ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={saving}
            onClick={() => void revertToPipelineFolder()}
          >
            {i18nT("Use the pipeline's folder")}
          </Button>
        ) : null}
      </div>
    </InspectorSection>
  );
}

function stepFolderId(
  config: Record<string, unknown> | null | undefined,
): string | null {
  const value = config?.[STEP_OUTPUT_FOLDER_KEY];
  return typeof value === "string" && value ? value : null;
}
