import { AssetTabContext } from "@/modules/library-tabs/AssetTabContext";
import { getWorkspaceOpenPath } from "@/hooks/workspaceRegistry";
import { lazy, Suspense, useContext, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import type {
  BlankFormKind,
  ProjectWorkspaceDialog,
  SourceBoundWorkspaceKind,
} from "@/modules/workspace/projectWorkspaceCreateActions";
import {
  createNamedItem,
  namingFor,
  type NamedCreateAction,
} from "@/modules/workspace/namedCreate";
import type { WorkspacePublishTarget } from "@/modules/workspace/useProjectWorkspaceAssetActions";
import type { WorkspaceArtifact } from "@/modules/publishing/api";
import { useLibraryCreateActivity } from "@/modules/library/createActivity";

const LazyPickSourceForWorkspaceDialog = lazy(() =>
  import("@/modules/workspace/PickSourceForWorkspaceDialog").then((module) => ({
    default: module.PickSourceForWorkspaceDialog,
  })),
);
const LazyUploadFilesDialog = lazy(() =>
  import("@/modules/workspace/UploadFilesDialog").then((module) => ({
    default: module.UploadFilesDialog,
  })),
);
const LazyPublishDialog = lazy(() =>
  import("@/modules/publishing/PublishDialog").then((module) => ({
    default: module.PublishDialog,
  })),
);
const LazyNameNewItemDialog = lazy(() =>
  import("@/modules/workspace/NameNewItemDialog").then((module) => ({
    default: module.NameNewItemDialog,
  })),
);
const LazyInstallAppTemplateDialog = lazy(() =>
  import("@/modules/app-templates/InstallAppTemplateDialog").then((module) => ({
    default: module.InstallAppTemplateDialog,
  })),
);
const LazyRenameWorkspaceDialog = lazy(() =>
  import("@/modules/publishing/WorkspaceManagementDialogs").then((module) => ({
    default: module.RenameWorkspaceDialog,
  })),
);

export function ProjectWorkspaceDialogs({
  projectId,
  folderId,
  renameTarget,
  setRenameTarget,
  publishTarget,
  setPublishTarget,
  nameTarget,
  setNameTarget,
  openDialog,
  setOpenDialog,
  uploadOnly = false,
  pickTarget,
  setPickTarget,
  reload,
}: {
  projectId: string | undefined;
  folderId?: string;
  renameTarget: WorkspaceArtifact | null;
  setRenameTarget: (target: WorkspaceArtifact | null) => void;
  publishTarget: WorkspacePublishTarget | null;
  setPublishTarget: (target: WorkspacePublishTarget | null) => void;
  nameTarget: NamedCreateAction | null;
  setNameTarget: (target: NamedCreateAction | null) => void;
  openDialog: ProjectWorkspaceDialog | null;
  setOpenDialog: (dialog: ProjectWorkspaceDialog | null) => void;
  uploadOnly?: boolean;
  pickTarget: SourceBoundWorkspaceKind | null;
  setPickTarget: (target: SourceBoundWorkspaceKind | null) => void;
  reload: () => void;
}) {
  const navigate = useNavigate();
  const createActivity = useLibraryCreateActivity();
  const inTabSet = useContext(AssetTabContext) !== null;

  async function openCreatedWorkspace(kind: BlankFormKind, id: string) {
    if (inTabSet && projectId) {
      navigate(getWorkspaceOpenPath(kind, projectId, id));
      return;
    }
    const { openWorkspaceInNewChat } = await import("@/modules/publishing/api");
    const conv = await openWorkspaceInNewChat(kind, id, "build");
    navigate(
      `/projects/${conv.project_id}/research?conversation=${conv.id}&agent=closed`,
    );
  }

  return (
    <>
      {renameTarget ? (
        <DialogChunk>
          <LazyRenameWorkspaceDialog
            open
            onOpenChange={(open) => !open && setRenameTarget(null)}
            artifact={renameTarget}
            onRenamed={() => {
              setRenameTarget(null);
              reload();
            }}
          />
        </DialogChunk>
      ) : null}
      {nameTarget && projectId && (
        <DialogChunk>
          <LazyNameNewItemDialog
            projectId={projectId}
            defaultFolderId={folderId}
            naming={namingFor(nameTarget)}
            onCancel={() => setNameTarget(null)}
            onCreate={async (name, destination) => {
              const action = nameTarget;
              setNameTarget(null);
              createActivity(name, async () => {
                const row = await createNamedItem(
                  action,
                  projectId,
                  name,
                  destination,
                );
                reload();
                return action.mode === "create-and-navigate"
                  ? () => navigate(action.redirectPath(projectId, row.id))
                  : () => openCreatedWorkspace(action.kind, row.id);
              });
            }}
          />
        </DialogChunk>
      )}
      {projectId && openDialog === "upload" ? (
        <DialogChunk>
          <LazyUploadFilesDialog
            open
            onOpenChange={(open) => setOpenDialog(open ? "upload" : null)}
            projectId={projectId}
            folderId={folderId}
            alwaysChunked={uploadOnly}
            onComplete={({ destination }) => {
              reload();
              if (destination && !uploadOnly) navigate(destination);
            }}
          />
        </DialogChunk>
      ) : null}
      {projectId && pickTarget ? (
        <DialogChunk>
          <LazyPickSourceForWorkspaceDialog
            open
            onOpenChange={(open) => {
              if (!open) setPickTarget(null);
            }}
            projectId={projectId}
            targetKind={pickTarget}
            folderId={folderId}
            onResolved={(_workspaceId, openPath) => {
              reload();
              navigate(openPath);
            }}
          />
        </DialogChunk>
      ) : null}
      {projectId && openDialog === "install-app-template" ? (
        <DialogChunk>
          <LazyInstallAppTemplateDialog
            projectId={projectId}
            folderId={folderId}
            onClose={() => setOpenDialog(null)}
            onInstalled={reload}
          />
        </DialogChunk>
      ) : null}
      {publishTarget && projectId ? (
        <DialogChunk>
          <LazyPublishDialog
            open
            onOpenChange={(open) => {
              if (!open) {
                setPublishTarget(null);
                reload();
              }
            }}
            projectId={projectId}
            sourceType={publishTarget.sourceType}
            sourceId={publishTarget.sourceId}
            sourceName={publishTarget.sourceName}
          />
        </DialogChunk>
      ) : null}
    </>
  );
}

function DialogChunk({ children }: { children: ReactNode }) {
  return <Suspense fallback={null}>{children}</Suspense>;
}
