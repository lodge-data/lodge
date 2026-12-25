import { useEffect } from "react";
import { toast } from "sonner";
import { startProjectDeletion, PROJECT_DELETION_FINISHED } from "@/hooks/useProjectDeletions";
import { useAuth } from "@/providers/AuthProvider";
import { useConfirm } from "@/providers/ConfirmProvider";
import type { Project } from "./useAdminProjects";

export function useAdminProjectDeletion(load: () => Promise<void>) {
  const confirm = useConfirm();
  const { user } = useAuth();
  useEffect(() => {
    const refresh = () => void load();
    window.addEventListener(PROJECT_DELETION_FINISHED, refresh);
    return () => window.removeEventListener(PROJECT_DELETION_FINISHED, refresh);
  }, [load]);
  return async (project: Project) => {
    if (!user || !(await confirm({
      title: `Delete project "${project.name}"?`,
      description: "This permanently deletes the project and its contents in the background. Stopping before records are removed preserves the project; stopping afterward pauses file cleanup.",
      requireText: project.name,
      confirmLabel: "Delete project",
    }))) return;
    try {
      await startProjectDeletion(project.id, user.user_id);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Delete failed");
    }
  };
}
