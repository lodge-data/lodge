import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { startProjectDeletion, useProjectDeletions } from "@/hooks/useProjectDeletions";
import { apiFetch } from "@/api/client";
import { useAuth } from "@/providers/AuthProvider";
import { defineSourceText } from "@/lib/i18n";


export interface Project {
  id: string;
  name: string;
  description?: string | null;
  owner_id?: string;
  tenant_id?: string | null;
  role?: "member" | "editor" | "admin" | null;
  effective_capabilities?: string[];
}

interface ActiveProjectContextValue {
  projects: Project[];
  projectsLoaded: boolean;
  activeProject: Project | null;
  activeProjectId: string | null;
  loading: boolean;
  switchProject: (id: string) => void;
  createProject: (name: string, description?: string) => Promise<Project>;
  deleteProject: (id: string) => Promise<void>;
  refresh: () => Promise<void>;
}

const STORAGE_KEY = "lodge.activeProject";
const PROJECT_ROUTE_PATTERN = /^\/projects\/([0-9a-f-]{36})(\/|$)/i;

const ActiveProjectContext = createContext<ActiveProjectContextValue | null>(
  null,
);

export function resolveActiveProjectId(
  projects: Project[],
  selectedId: string | null,
): string | null {
  if (!selectedId) return null;
  return projects.some((project) => project.id === selectedId)
    ? selectedId
    : null;
}

export function shouldLoadProjects(
  user: { is_admin?: boolean } | null,
): boolean {
  return user !== null;
}

function projectIdFromLocation(): string | null {
  if (typeof window === "undefined") return null;
  return projectIdFromPathname(window.location.pathname);
}

function projectIdFromPathname(pathname: string): string | null {
  return pathname.match(PROJECT_ROUTE_PATTERN)?.[1] ?? null;
}

function useActiveProjectState(): ActiveProjectContextValue {
  const { user } = useAuth();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(
    () => projectIdFromLocation() ?? localStorage.getItem(STORAGE_KEY),
  );
  const [loading, setLoading] = useState(false);
  const [projectsLoaded, setProjectsLoaded] = useState(false);

  // Admins see all projects across the system; regular users only their own.
  const endpoint = user?.is_admin ? "/admin/projects" : "/projects";

  const loadProjects = useCallback(async () => {
    if (!shouldLoadProjects(user)) {
      setProjects([]);
      setLoading(false);
      setProjectsLoaded(true);
      return;
    }
    setLoading(true);
    try {
      const data = await apiFetch<Project[]>(endpoint);
      const normalized: Project[] = data.map((project) =>
        user?.is_admin && !project.role
          ? { ...project, role: "admin" as const }
          : project,
      );
      setProjects(normalized);
      if (normalized.length > 0) {
        const stored = localStorage.getItem(STORAGE_KEY);
        if (!stored || !normalized.find((p) => p.id === stored)) {
          setActiveProjectId(normalized[0].id);
          localStorage.setItem(STORAGE_KEY, normalized[0].id);
        }
      }
    } catch {
      setProjects([]);
    } finally {
      setLoading(false);
      setProjectsLoaded(true);
    }
  }, [endpoint, user]);

  useEffect(() => {
    if (projectIdFromPathname(pathname)) {
      return;
    }
    const timer = window.setTimeout(() => void loadProjects(), 0);
    return () => window.clearTimeout(timer);
  }, [loadProjects, pathname]);

  const switchProject = useCallback((id: string) => {
    setActiveProjectId(id);
    localStorage.setItem(STORAGE_KEY, id);
  }, []);

  const createProject = useCallback(
    async (name: string, description?: string): Promise<Project> => {
      const project = await apiFetch<Project>("/projects", {
        method: "POST",
        body: JSON.stringify({ name, description }),
      });
      const normalized = project.role
        ? project
        : { ...project, role: "admin" as const };
      setProjects((prev) => [...prev, normalized]);
      setActiveProjectId(project.id);
      localStorage.setItem(STORAGE_KEY, project.id);
      return normalized;
    },
    [],
  );

  const leaveRemovedProject = useCallback((projectId: string) => {
    if (projectIdFromPathname(pathname) === projectId) navigate("/", { replace: true });
  }, [pathname, navigate]);
  useProjectDeletions(user?.user_id, loadProjects, leaveRemovedProject);

  const deleteProject = useCallback(async (id: string) => {
    if (!user) throw new Error("Sign in to delete a project");
    await startProjectDeletion(id, user.user_id);
  }, [user]);

  const resolvedActiveProjectId =
    projects.length === 0
      ? activeProjectId
      : resolveActiveProjectId(projects, activeProjectId);
  const activeProject =
    projects.find((p) => p.id === resolvedActiveProjectId) ?? null;

  return {
    projects,
    projectsLoaded,
    activeProject,
    activeProjectId: resolvedActiveProjectId,
    loading,
    switchProject,
    createProject,
    deleteProject,
    refresh: loadProjects,
  };
}

export function ActiveProjectProvider({ children }: { children: ReactNode }) {
  const value = useActiveProjectState();
  return createElement(ActiveProjectContext.Provider, { value }, children);
}

export function ScopedActiveProjectProvider({
  projectId,
  children,
}: {
  projectId: string;
  children: ReactNode;
}) {
  const value: ActiveProjectContextValue = {
    projects: [],
    projectsLoaded: true,
    activeProject: null,
    activeProjectId: projectId,
    loading: false,
    switchProject: () => undefined,
    createProject: async () => {
      throw new Error(
        defineSourceText("Project creation is unavailable in an embedded network."),
      );
    },
    deleteProject: async () => {
      throw new Error(
        defineSourceText("Project deletion is unavailable in an embedded network."),
      );
    },
    refresh: async () => undefined,
  };
  return createElement(ActiveProjectContext.Provider, { value }, children);
}

/** The active project when the caller sits inside an ActiveProjectProvider,
 * otherwise null. For hooks that only use the project as a default. */
export function useOptionalActiveProject(): Project | null {
  return useContext(ActiveProjectContext)?.activeProject ?? null;
}

export function useActiveProject(): ActiveProjectContextValue {
  const ctx = useContext(ActiveProjectContext);
  if (!ctx) {
    throw new Error(
      defineSourceText("useActiveProject must be used within an ActiveProjectProvider"),
    );
  }
  return ctx;
}
