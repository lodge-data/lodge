import { IconAlertTriangle, IconFolderShare } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { extractErrorMessage } from "@/api/response";
import { useI18n } from "@/lib/i18n";
import { libraryApi, type FolderOut } from "@/modules/library/api";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { folderPathLabel } from "@/modules/library/libraryFormat";
import {
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
} from "@/modules/pipelines/api";
import {
  getPipelineOutputDestination,
  type PipelineOutputDestination,
} from "@/modules/pipelines/pipelineOutputFolderApi";

interface OutputPlacement {
  destination: PipelineOutputDestination;
  folder: FolderOut;
}

/** Shows where a pipeline's outputs land and lets the person change it. */
export function WorkflowOutputFolder({
  definition,
  onDefinitionUpdated,
}: {
  definition: ManagedPipelineDefinition | null;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [placement, setPlacement] = useState<OutputPlacement | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const definitionId = definition?.id;
  const projectId = definition?.project_id;

  const load = useCallback(async () => {
    if (!definitionId || !projectId) return;
    setError("");
    try {
      const destination = await getPipelineOutputDestination(definitionId);
      const folder = await libraryApi.folder(
        projectId,
        destination.folder_id ?? "root",
      );
      setPlacement({ destination, folder });
    } catch (cause) {
      setError(extractErrorMessage(cause, i18nT("Something went wrong")));
    }
  }, [definitionId, projectId]);

  // Loaded only while the dialog is open: most pipeline visits never ask.
  useEffect(() => {
    if (open) void load();
  }, [open, load, definition?.output_folder_id]);

  async function save(folderId: string | null) {
    if (!definitionId) return;
    setSaving(true);
    try {
      onDefinitionUpdated(
        await updateManagedPipelineDefinition(definitionId, {
          output_folder_id: folderId,
        }),
      );
    } finally {
      setSaving(false);
    }
  }

  const path = placement ? folderPathLabel(placement.folder.path) : null;
  return (
    <>
      <CompactIconButton
        label={i18nT("Where outputs land")}
        tooltip={
          path
            ? i18nT("Outputs land in {value0}", { value0: path })
            : i18nT("Where outputs land")
        }
        variant="outline"
        onClick={() => setOpen(true)}
        disabled={!definition}
        data-testid="workflow-output-folder"
      >
        <IconFolderShare className="h-4 w-4" />
      </CompactIconButton>
      {open && projectId ? (
        <Dialog
          open
          onOpenChange={(next) => !next && !saving && setOpen(false)}
        >
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>{i18nT("Where outputs land")}</DialogTitle>
              <DialogDescription>
                {i18nT(
                  "Tables and files this pipeline creates go to this folder. Outputs are shared with the project, so My files is not available.",
                )}
              </DialogDescription>
            </DialogHeader>
            <CreateDestinationField
              projectId={projectId}
              label={i18nT("Outputs land in")}
              sharedOnly
              disabled={saving}
              destination={{
                folder: placement?.folder ?? null,
                error,
                setFolder: (folder) => save(folder.id),
              }}
            />
            {placement?.destination.chosen_unavailable ? (
              <p
                role="status"
                className="flex items-start gap-2 text-xs text-amber-700 dark:text-amber-300"
              >
                <IconAlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                {i18nT(
                  "The chosen folder is in the trash or private, so outputs land in the pipeline's folder. Choose another folder to change it.",
                )}
              </p>
            ) : placement?.destination.follows_pipeline ? (
              <p className="text-xs text-muted-foreground">
                {i18nT(
                  "This is the pipeline's own folder. Moving the pipeline moves where its new outputs land.",
                )}
              </p>
            ) : null}
            <DialogFooter>
              {placement?.destination.output_folder_id ? (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={saving}
                  onClick={() =>
                    void save(null).catch((cause: unknown) =>
                      setError(
                        extractErrorMessage(
                          cause,
                          i18nT("Something went wrong"),
                        ),
                      ),
                    )
                  }
                >
                  {i18nT("Use the pipeline's folder")}
                </Button>
              ) : null}
              <Button
                size="sm"
                disabled={saving}
                onClick={() => setOpen(false)}
              >
                {i18nT("Done")}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}
    </>
  );
}
