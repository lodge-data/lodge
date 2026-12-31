import type { AppCompileResult, AppWorkspaceRead } from "./types";
import { defineSourceText } from "@/lib/i18n";


export async function saveAndCompileAppWorkspace({
  save,
  compile,
  onSaved,
}: {
  save: () => Promise<AppWorkspaceRead | null>;
  compile: (
    sourceFiles: Record<string, string>,
    dependencies: Record<string, string>,
  ) => Promise<AppCompileResult>;
  onSaved?: (workspace: AppWorkspaceRead) => boolean | void;
}): Promise<AppCompileResult | null> {
  const saved = await save();
  if (!saved) return null;
  if (onSaved?.(saved) === false) return null;
  return compile(saved.source_files, saved.dependencies);
}

export async function loadAndCompileAppWorkspace({
  expectedRevision,
  load,
  compile,
  onLoaded,
}: {
  expectedRevision?: number;
  load: () => Promise<AppWorkspaceRead>;
  compile: (
    sourceFiles: Record<string, string>,
    dependencies: Record<string, string>,
  ) => Promise<AppCompileResult>;
  onLoaded?: (workspace: AppWorkspaceRead) => boolean | void;
}): Promise<{ workspace: AppWorkspaceRead; result: AppCompileResult } | null> {
  const workspace = await load();
  // A newer save is what the person should see. An older one means this read
  // has not caught up with the save that was asked for.
  if (expectedRevision !== undefined && workspace.revision < expectedRevision) {
    throw new Error(
      defineSourceText("revision conflict: expected {value0}, current {value1}", { value0: expectedRevision, value1: workspace.revision }),
    );
  }
  if (onLoaded?.(workspace) === false) return null;
  const result = await compile(workspace.source_files, workspace.dependencies);
  return { workspace, result };
}
