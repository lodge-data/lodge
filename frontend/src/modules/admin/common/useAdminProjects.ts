import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import { useActiveProject } from "@/hooks/useActiveProject";

export interface AdminProjectOption {
  id: string;
  name: string;
}

// One /admin/projects fetch per session, shared across every admin page that
// mounts this hook. Failures are not cached, so a later mount retries.
let cachedProjects: AdminProjectOption[] | null = null;
let inflightProjects: Promise<AdminProjectOption[]> | null = null;

function fetchAdminProjects(): Promise<AdminProjectOption[]> {
  if (cachedProjects) return Promise.resolve(cachedProjects);
  if (!inflightProjects) {
    inflightProjects = apiFetch<AdminProjectOption[]>("/admin/projects")
      .then((rows) => {
        cachedProjects = [...(rows ?? [])].sort((a, b) =>
          a.name.localeCompare(b.name),
        );
        return cachedProjects;
      })
      .finally(() => {
        inflightProjects = null;
      });
  }
  return inflightProjects;
}

export function useAdminProjects({
  requestedProjectId,
  onError,
}: {
  requestedProjectId: string;
  onError: (message: string) => void;
}) {
  const { activeProjectId, switchProject } = useActiveProject();
  const [projects, setProjects] = useState<AdminProjectOption[]>(
    cachedProjects ?? [],
  );
  const [projectId, setProjectId] = useState("");
  const [loadingProjects, setLoadingProjects] = useState(
    cachedProjects === null,
  );

  useEffect(() => {
    let cancelled = false;
    fetchAdminProjects()
      .then((sorted) => {
        if (cancelled) return;
        setProjects(sorted);
        setProjectId((current) => {
          if (current) return current;
          if (
            requestedProjectId &&
            sorted.some((project) => project.id === requestedProjectId)
          ) {
            return requestedProjectId;
          }
          if (
            activeProjectId &&
            sorted.some((project) => project.id === activeProjectId)
          ) {
            return activeProjectId;
          }
          return sorted[0]?.id || "";
        });
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          onError(
            err instanceof Error ? err.message : "Failed to load projects",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingProjects(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeProjectId, onError, requestedProjectId]);

  const selectProject = useCallback(
    (id: string) => {
      setProjectId(id);
      switchProject(id);
    },
    [switchProject],
  );

  return { projects, projectId, setProjectId: selectProject, loadingProjects };
}
