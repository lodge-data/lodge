import {
  Fragment,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";

import { setApiEnvironmentContext } from "@/api/client";
import { getViewAs, subscribeViewAs } from "@/api/viewAs";
import { LodgeLoadingScreen } from "@/components/layout/LodgeLoadingScreen";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useAuth } from "@/providers/AuthProvider";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { AGENT_BRANCH_CHECKOUT_EVENT } from "@/hooks/researchStreamPump";

import { branchApi, canCheckoutBranch, type ProjectBranch } from "./api";
import {
  ProjectBranchContext,
  type ProjectBranchContextValue,
} from "./ProjectBranchContext";
import {
  rebindProjectAgentRunToBranch,
  stopProjectAgentRunsBeforeSwitch,
} from "./activeProjectAgentRun";
import {
  isViewedProject,
  rememberBranch,
  rememberedBranch,
} from "./viewedBranch";
import { defineSourceText, useI18n } from "@/lib/i18n";

const PROJECT_ID_PATTERN = /^\/projects\/([0-9a-f-]{36})(?:\/|$)/i;

function projectIdFromPath(pathname: string): string | null {
  return pathname.match(PROJECT_ID_PATTERN)?.[1] ?? null;
}

export function ProjectBranchProvider({ children }: { children: ReactNode }) {
  const { t: i18nT } = useI18n();
  const { user, loading: authLoading } = useAuth();
  const { pathname, search } = useLocation();
  const previewPath =
    /^\/projects\/[0-9a-f-]{36}\/apps\/[0-9a-f-]{36}\/run\/?$/i.test(pathname);
  const previewValues = previewPath
    ? new URLSearchParams(search).getAll("branch")
    : [];
  const previewBranch =
    previewValues.length === 1
      ? previewValues[0] || "invalid"
      : previewValues.length
        ? "invalid"
        : null;
  const {
    projects,
    loading: projectsLoading,
    refresh: refreshProjects,
  } = useActiveProject();
  const projectId = projectIdFromPath(pathname);
  const project = projects.find((candidate) => candidate.id === projectId);
  const entitlements = useProjectEntitlements(projectId);
  const canManage = entitlements.has("branch.write");
  const canReadBranch = entitlements.has("branch.read");
  // Viewing as someone is read only, so seeing a branch as them needs no more
  // than reading it, whether or not they could check it out themselves.
  const [, setViewAsSession] = useState(() => getViewAs()?.sessionId);
  useEffect(
    () => subscribeViewAs((view) => setViewAsSession(view?.sessionId)),
    [],
  );
  const viewing = isViewedProject(projectId);
  const canSelect = canManage || (viewing && canReadBranch);
  const navigate = useNavigate();
  const [environments, setEnvironments] = useState<ProjectBranch[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const selectionKey = `${projectId ?? "global"}:${previewBranch ?? "default"}`;
  const [resolvedSelectionKey, setResolvedSelectionKey] = useState<
    string | null
  >(null);
  const [appliedScopeKey, setAppliedScopeKey] = useState("main");
  const [completedProjectLookup, setCompletedProjectLookup] = useState<{
    projectId: string;
    refresh: typeof refreshProjects;
  } | null>(null);
  const projectRefreshAttempt = useRef<{
    projectId: string;
    refresh: typeof refreshProjects;
  } | null>(null);

  useEffect(() => {
    if (!projectId || project || projectsLoading) return;
    const previous = projectRefreshAttempt.current;
    if (
      previous?.projectId === projectId &&
      previous.refresh === refreshProjects
    ) {
      return;
    }
    projectRefreshAttempt.current = { projectId, refresh: refreshProjects };
    void refreshProjects().finally(() => {
      setCompletedProjectLookup({ projectId, refresh: refreshProjects });
    });
  }, [project, projectId, projectsLoading, refreshProjects]);

  const activeEnvironment =
    environments.find(
      (environment) =>
        environment.id === activeId &&
        environment.project_id === projectId &&
        canCheckoutBranch(environment),
    ) ?? null;

  const refreshEnvironments = useCallback(async () => {
    if (!projectId || (!canSelect && !(previewBranch && canReadBranch))) {
      setEnvironments([]);
      return [];
    }
    setLoading(true);
    try {
      const next = (await branchApi.list(projectId)).filter(
        (environment) =>
          environment.project_id === projectId &&
          canCheckoutBranch(environment) &&
          (!previewBranch || environment.status === "active"),
      );
      setEnvironments(next);
      return next;
    } finally {
      setLoading(false);
    }
  }, [canSelect, canReadBranch, previewBranch, projectId]);

  useEffect(() => {
    // Resolve capabilities before mounting a scope that would immediately be replaced.
    if (entitlements.loading) return;
    if (
      !projectId ||
      (!canSelect && !previewBranch) ||
      previewBranch === "main"
    ) {
      const clearSelection = window.setTimeout(() => {
        setActiveId(null);
        setEnvironments([]);
        setPreviewError(false);
        setResolvedSelectionKey(selectionKey);
      }, 0);
      return () => window.clearTimeout(clearSelection);
    }
    if (
      previewBranch &&
      (!canReadBranch ||
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
          previewBranch,
        ))
    ) {
      setActiveId(null);
      setPreviewError(true);
      setResolvedSelectionKey(selectionKey);
      return;
    }
    const stored = previewBranch ?? rememberedBranch(projectId);
    let cancelled = false;
    const load = window.setTimeout(() => {
      setResolvedSelectionKey(null);
      void refreshEnvironments()
        .then((next) => {
          if (cancelled) return;
          setPreviewError(false);
          if (
            stored &&
            !next.some((environment) => environment.id === stored)
          ) {
            if (previewBranch) setPreviewError(true);
            else rememberBranch(projectId, null);
            setActiveId(null);
            setResolvedSelectionKey(selectionKey);
            return;
          }
          setActiveId(stored);
          setResolvedSelectionKey(selectionKey);
        })
        .catch((error) => {
          if (cancelled) return;
          setActiveId(null);
          setPreviewError(Boolean(previewBranch));
          setResolvedSelectionKey(selectionKey);
          toast.error(
            error instanceof Error
              ? error.message
              : i18nT("Project branches could not be loaded"),
          );
        });
    }, 0);
    return () => {
      cancelled = true;
      window.clearTimeout(load);
    };
  }, [
    canSelect,
    canReadBranch,
    entitlements.loading,
    i18nT,
    previewBranch,
    projectId,
    refreshEnvironments,
    selectionKey,
  ]);

  const scopeKey = `${projectId ?? "global"}:${project?.tenant_id ?? ""}:${activeEnvironment?.id ?? "main"}`;

  const applyScope = useCallback(
    (environment: ProjectBranch | null) => {
      if (projectId && project) {
        setApiEnvironmentContext({
          projectId,
          environmentId: environment?.id ?? null,
          tenantId: project.tenant_id,
        });
      } else {
        setApiEnvironmentContext(null);
      }
      setAppliedScopeKey(
        `${projectId ?? "global"}:${project?.tenant_id ?? ""}:${environment?.id ?? "main"}`,
      );
      if (projectId && environment) {
        document.documentElement.dataset.environment = "branch";
        return;
      }
      delete document.documentElement.dataset.environment;
    },
    [projectId, project],
  );

  useEffect(() => {
    const sync = window.setTimeout(() => applyScope(activeEnvironment), 0);
    return () => window.clearTimeout(sync);
  }, [activeEnvironment, applyScope]);

  // A replayed run can report several switches at once. The last one is where
  // the agent is, whichever branch list answers first.
  const latestCheckout = useRef(0);
  useEffect(() => {
    if (!projectId || !canManage) return;
    const handleAgentCheckout = (rawEvent: Event) => {
      const event = rawEvent as CustomEvent<{
        projectId?: unknown;
        environmentId?: unknown;
        conversationId?: unknown;
      }>;
      if (event.detail?.projectId !== projectId) return;
      const environmentId = event.detail?.environmentId;
      const conversationId = event.detail?.conversationId;
      if (typeof conversationId !== "string" || !conversationId) return;
      const checkout = ++latestCheckout.current;
      if (environmentId === null) {
        rebindProjectAgentRunToBranch(projectId, conversationId, null);
        applyScope(null);
        rememberBranch(projectId, null);
        setActiveId(null);
        void refreshEnvironments();
        return;
      }
      if (typeof environmentId !== "string" || !environmentId) return;
      void refreshEnvironments()
        .then((available) => {
          if (checkout !== latestCheckout.current) return;
          const target = available.find(
            (environment) => environment.id === environmentId,
          );
          if (!target) {
            throw new Error(
              defineSourceText("The agent-created branch could not be loaded."),
            );
          }
          rebindProjectAgentRunToBranch(projectId, conversationId, target.id);
          applyScope(target);
          rememberBranch(projectId, target.id);
          setActiveId(target.id);
        })
        .catch((error) => {
          toast.error(
            error instanceof Error
              ? error.message
              : i18nT("The agent-created branch could not be checked out"),
          );
        });
    };
    window.addEventListener(AGENT_BRANCH_CHECKOUT_EVENT, handleAgentCheckout);
    return () =>
      window.removeEventListener(
        AGENT_BRANCH_CHECKOUT_EVENT,
        handleAgentCheckout,
      );
  }, [applyScope, canManage, i18nT, projectId, refreshEnvironments]);

  // The scope leaves the request headers the moment the path names another
  // project, and on unmount. A layout-phase cleanup runs before any passive
  // effect of the new project fires a request: the entitlement check and the
  // project list refresh otherwise carried the old project's branch, every
  // route answered "Project branch not found", and the branch control stayed
  // hidden for the whole visit.
  useLayoutEffect(
    () => () => {
      setApiEnvironmentContext(null);
      delete document.documentElement.dataset.environment;
    },
    [projectId],
  );

  const assertServerAgentIdle = useCallback(async () => {
    if (!projectId) return;
    const lock = await branchApi.switchLock(projectId, activeId);
    if (lock.blocked) {
      throw new Error(
        lock.message ??
          defineSourceText(
            "Stop the running agent and wait for it to finish before switching branches.",
          ),
      );
    }
  }, [activeId, projectId]);

  const stopCurrentBranchAgents = useCallback(
    async (destinationEnvironmentId: string | null) => {
      if (!projectId) return;
      await stopProjectAgentRunsBeforeSwitch(
        projectId,
        destinationEnvironmentId,
      );
      const state = await branchApi.stopAgents(projectId, activeId);
      if (state.blocked) {
        throw new Error(
          state.message ??
            defineSourceText(
              "The agent did not stop before the branch switch timed out.",
            ),
        );
      }
    },
    [activeId, projectId],
  );

  const selectEnvironment = useCallback(
    async (environment: ProjectBranch) => {
      if (!projectId) return;
      if (!canCheckoutBranch(environment))
        throw new Error("This branch is read-only and cannot be checked out.");
      await stopCurrentBranchAgents(environment.id);
      await assertServerAgentIdle();
      applyScope(environment);
      rememberBranch(projectId, environment.id);
      setActiveId(environment.id);
    },
    [applyScope, assertServerAgentIdle, projectId, stopCurrentBranchAgents],
  );

  const createBranch = useCallback(
    async (name: string) => {
      if (!projectId) {
        throw new Error(
          defineSourceText("Open a project before creating a branch."),
        );
      }
      await stopCurrentBranchAgents(activeId);
      await assertServerAgentIdle();
      const created = await branchApi.create(projectId, name);
      setEnvironments((current) => [
        created,
        ...current.filter((environment) => environment.id !== created.id),
      ]);
      await selectEnvironment(created);
      return created;
    },
    [
      activeId,
      assertServerAgentIdle,
      projectId,
      selectEnvironment,
      stopCurrentBranchAgents,
    ],
  );

  const enterBranch = useCallback(
    async (environmentId?: string) => {
      let available = environments;
      if (
        !available.length ||
        (environmentId &&
          !available.some((environment) => environment.id === environmentId))
      ) {
        available = await refreshEnvironments();
      }
      let target = environmentId
        ? available.find((environment) => environment.id === environmentId)
        : (available.find((environment) => environment.id === activeId) ??
          available[0]);
      if (!target) {
        if (environmentId)
          throw new Error("This branch is unavailable for checkout.");
        target = await createBranch("Untitled branch");
      } else {
        await selectEnvironment(target);
      }
      return target;
    },
    [
      activeId,
      createBranch,
      environments,
      refreshEnvironments,
      selectEnvironment,
    ],
  );

  const exitBranch = useCallback(async () => {
    await stopCurrentBranchAgents(null);
    await assertServerAgentIdle();
    if (projectId) rememberBranch(projectId, null);
    applyScope(null);
    setActiveId(null);
  }, [applyScope, assertServerAgentIdle, projectId, stopCurrentBranchAgents]);

  // Looking at another version while viewing as someone. Nothing runs or saves in
  // that view, so no agent has to stop first.
  const viewBranch = useCallback(
    (environmentId: string | null) => {
      if (!projectId || !isViewedProject(projectId)) return;
      rememberBranch(projectId, environmentId);
      if (previewBranch) {
        const next = new URLSearchParams(search);
        next.set("branch", environmentId ?? "main");
        navigate({ pathname, search: `?${next}` }, { replace: true });
        return;
      }
      applyScope(
        environments.find((environment) => environment.id === environmentId) ??
          null,
      );
      setActiveId(environmentId);
    },
    [
      applyScope,
      environments,
      navigate,
      pathname,
      previewBranch,
      projectId,
      search,
    ],
  );

  const value = useMemo<ProjectBranchContextValue>(
    () => ({
      projectId,
      canManage,
      environments,
      activeEnvironment,
      isBranch: activeEnvironment !== null,
      loading,
      enterBranch,
      exitBranch,
      createBranch,
      viewBranch,
      refreshEnvironments,
    }),
    [
      activeEnvironment,
      canManage,
      createBranch,
      enterBranch,
      environments,
      exitBranch,
      loading,
      projectId,
      refreshEnvironments,
      viewBranch,
    ],
  );

  const projectResolutionFinished =
    Boolean(project) ||
    (!projectsLoading &&
      completedProjectLookup?.projectId === projectId &&
      completedProjectLookup.refresh === refreshProjects);
  const branchSelectionReady =
    !projectId ||
    (!entitlements.loading &&
      projectResolutionFinished &&
      resolvedSelectionKey === selectionKey);
  const scopeReady = branchSelectionReady && appliedScopeKey === scopeKey;

  return (
    <ProjectBranchContext.Provider value={value}>
      {!authLoading && !user ? (
        children
      ) : previewError && branchSelectionReady ? (
        <main role="alert" className="p-6 text-sm">
          {i18nT(
            "This test app is unavailable or you do not have access to it.",
          )}
        </main>
      ) : scopeReady ? (
        <Fragment key={`${projectId ?? "global"}:${scopeKey}`}>
          {children}
        </Fragment>
      ) : (
        <LodgeLoadingScreen
          label={defineSourceText("Switching project branch")}
        />
      )}
    </ProjectBranchContext.Provider>
  );
}
