import { useState } from "react";
import { ProjectWorkspaceDialogs as ProjectDialogs } from "@/modules/workspace/ProjectWorkspaceDialogs";
import type { NamedCreateAction } from "@/modules/workspace/namedCreate";
import type {
  ProjectWorkspaceDialog,
  SourceBoundWorkspaceKind,
} from "@/modules/workspace/projectWorkspaceCreateActions";
import { PROJECT_WORKSPACE_CREATE_SPECS } from "@/modules/workspace/projectWorkspaceCreateActions";
import { useProjectWorkspaceCreateAction } from "@/modules/workspace/useProjectWorkspaceCreateAction";
import type { WorkspacePublishTarget } from "@/modules/workspace/useProjectWorkspaceAssetActions";
import { publicationSourceForWorkspaceKind } from "@/modules/publishing/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { useI18n } from "@/lib/i18n";
import type { LibraryItem } from "./api";
import type { useLibraryActions } from "./useLibraryActions";
import { LibraryNameDialog } from "./LibraryNameDialog";
import { LibraryFolderPicker } from "./LibraryFolderPicker";
import { LibraryAccessDialog } from "./LibraryAccessDialog";
import { LibraryKeyboardHelp } from "./LibraryKeyboardHelp";
import { LibraryMyFilesMoveDialog } from "./LibraryMyFilesMoveDialog";
import { LibraryAnnotateDialog } from "./LibraryAnnotateDialog";
import { useLibraryCreateActivity } from "./createActivity";
export function useLibraryDialogs({
  projectId,
  folderId,
  canWrite,
  trash,
  actions,
  refresh,
  chooseFiles,
  root,
}: {
  projectId: string;
  folderId: string | undefined;
  canWrite: boolean;
  trash: boolean;
  actions: ReturnType<typeof useLibraryActions>;
  refresh: () => void;
  chooseFiles: (directory: boolean) => void;
  root: React.RefObject<HTMLElement | null>;
}) {
  const { t: i18nT } = useI18n();
  const createActivity = useLibraryCreateActivity();
  const [nameTarget, setNameTarget] = useState<NamedCreateAction | null>(null);
  const [openDialog, setOpenDialog] = useState<ProjectWorkspaceDialog | null>(
    null,
  );
  const [pickTarget, setPickTarget] = useState<SourceBoundWorkspaceKind | null>(
    null,
  );
  const [publishTarget, setPublishTarget] =
    useState<WorkspacePublishTarget | null>(null);
  const [help, setHelp] = useState(false);
  const createAction = useProjectWorkspaceCreateAction({
    projectId,
    folderId,
    setNameTarget,
    setOpenDialog,
    setPickTarget,
  });
  const create = (kind: string) => {
    if (!canWrite || trash) return;
    if (kind === "folder") return actions.setDialog({ kind: "folder" });
    if (kind === "upload-folder") return chooseFiles(true);
    if (kind === "menu")
      return root.current
        ?.querySelector<HTMLButtonElement>("[data-library-new]")
        ?.click();
    const spec = PROJECT_WORKSPACE_CREATE_SPECS.find(
      (spec) => spec.id === kind,
    );
    if (spec) createAction(spec);
  };
  const publish = (item: LibraryItem) => {
    const sourceType = publicationSourceForWorkspaceKind(
      item.asset ? getAssetKindMeta(item.asset.kind).chatKind : null,
    );
    if (sourceType)
      setPublishTarget({
        sourceType,
        sourceId: item.id,
        sourceName: item.name,
      });
  };
  const dialog = actions.dialog;
  const close = () => actions.setDialog(null);
  const rendered = (
    <>
      {actions.crossing && (
        <LibraryMyFilesMoveDialog
          preview={actions.crossing.preview}
          onAnswer={actions.crossing.answer}
        />
      )}
      {dialog?.kind === "folder" && (
        <LibraryNameDialog
          title={i18nT("New folder")}
          initialName={i18nT("Untitled folder")}
          maxLength={255}
          onSave={async (name) => {
            close();
            createActivity(name, () => actions.createFolder(name));
          }}
          onClose={close}
        />
      )}
      {dialog?.kind === "rename" && (
        <LibraryNameDialog
          title={i18nT("Rename")}
          initialName={dialog.item.name}
          maxLength={
            ["folder", "shortcut"].includes(dialog.item.type) ? 255 : 1024
          }
          onSave={(name) => actions.rename(dialog.item, name)}
          onClose={close}
        />
      )}
      {(dialog?.kind === "move" || dialog?.kind === "shortcut") && (
        <LibraryFolderPicker
          projectId={projectId}
          title={
            dialog.kind === "move" ? i18nT("Move to") : i18nT("Add shortcut")
          }
          initialFolder={folderId ?? "root"}
          disabledFolders={dialog.items
            .filter((item) => item.type === "folder")
            .map((item) => item.id)}
          onChoose={async (folder) => {
            if (dialog.kind === "move") {
              void actions.run(async () => {
                await actions.move(dialog.items, folder.id, true);
              });
            } else await actions.shortcut(dialog.items, folder.id);
          }}
          onClose={close}
        />
      )}
      {dialog?.kind === "annotate" && dialog.item.asset && (
        <LibraryAnnotateDialog
          projectId={projectId}
          item={dialog.item}
          asset={dialog.item.asset}
          onSaved={refresh}
          onClose={close}
        />
      )}
      {dialog?.kind === "share" && (
        <LibraryAccessDialog
          projectId={projectId}
          item={dialog.item}
          onClose={close}
          onSaved={refresh}
        />
      )}
      {help && <LibraryKeyboardHelp onClose={() => setHelp(false)} />}
      {(nameTarget || openDialog || pickTarget || publishTarget) && (
        <ProjectDialogs
          projectId={projectId}
          folderId={folderId}
          renameTarget={null}
          setRenameTarget={() => undefined}
          publishTarget={publishTarget}
          setPublishTarget={setPublishTarget}
          nameTarget={nameTarget}
          setNameTarget={setNameTarget}
          openDialog={openDialog}
          setOpenDialog={setOpenDialog}
          uploadOnly={!canWrite}
          pickTarget={pickTarget}
          setPickTarget={setPickTarget}
          reload={refresh}
        />
      )}
    </>
  );
  return {
    create,
    createAction,
    openUpload: () => setOpenDialog("upload"),
    publish,
    showHelp: () => setHelp(true),
    hasDialog: Boolean(
      dialog ||
      actions.crossing ||
      help ||
      nameTarget ||
      openDialog ||
      pickTarget ||
      publishTarget,
    ),
    rendered,
  };
}
