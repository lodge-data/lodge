import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import { toast } from "sonner";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import type { WritebackReview } from "./writeback-review/types";
import type { WorkspaceCommandHandler } from "@/modules/research-agent/workspaceCommandTypes";
import { useTheme } from "@/providers/ThemeProvider";
import {
  appIdeErrorMessage,
  appIdeSaveFailure,
  ideSessionExpiryDelay,
} from "./appIdeModel";
import { pollAppIdeSessionReady } from "./appIdeReadiness";
import {
  AppIdeSessionCoordinator,
  saveActiveAppIdeSession,
  type ActiveAppIdeSession,
} from "./appIdeSessionCoordinator";
import {
  closeAppIdeSession,
  createAppIdeSession,
  fetchAppWorkspace,
  fetchAppWorkspaceSource,
  fetchAppIdeSessionStatus,
  saveAppIdeSession,
} from "./api";
import { workspaceIdFrom } from "./appWorkspaceModel";
import { AppWorkspaceLoadingSkeleton } from "./AppWorkspaceSkeletons";
import {
  AppWorkspaceWorkbench,
  type AppWorkspacePresentation,
} from "./AppWorkspaceWorkbench";
import type {
  AppIdeSession,
  AppWorkbenchView,
  AppWorkspaceRead,
} from "./types";
import { useAppWorkspaceAgentBridge } from "./useAppWorkspaceAgentBridge";
import { useAppWorkspacePreviewBuild } from "./useAppWorkspacePreviewBuild";
import { useAppPreviewRunRequests } from "./useAppPreviewRunRequests";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";

const ACTIVE_EDITOR_RELOAD_MESSAGE =
  defineText("Reloading will close the active editor session. Any changes not saved to Lodge may be lost.");
const IDE_AUTHORIZATION_REFRESH_MS = 15_000;
interface AppWorkspaceProps {
  initialData?: Record<string, unknown> | null;
  expectedProjectId?: string;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  refreshRef?: MutableRefObject<(() => void) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
  presentation?: AppWorkspacePresentation;
  /** Told the app's name each time the workspace loads. */
  onNameLoaded?: (name: string) => void;
}
export function AppWorkspace({
  initialData,
  expectedProjectId,
  commandRef,
  contextRef,
  refreshRef,
  pushSnapshot,
  presentation = "workbench",
  onNameLoaded,
}: AppWorkspaceProps) {
  const { t: i18nT } = useI18n();
  const workspaceId = workspaceIdFrom(initialData);
  const { resolved: colorScheme, tone } = useTheme();
  const [workspace, setWorkspace] = useState<AppWorkspaceRead | null>(null);
  const [activeIdeSession, setActiveIdeSession] =
    useState<ActiveAppIdeSession | null>(null);
  const [ideSessionGeneration, setIdeSessionGeneration] = useState(0);
  const [ideReadinessGeneration, setIdeReadinessGeneration] = useState(0);
  const [ideLoading, setIdeLoading] = useState(true);
  const [ideReady, setIdeReady] = useState(false);
  const [ideFrameLoaded, setIdeFrameLoaded] = useState(false);
  const [ideError, setIdeError] = useState<string | null>(null);
  const [view, setView] = useState<AppWorkbenchView>("preview");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const workspaceAvailable = workspace !== null;
  const entitlements = useProjectEntitlements(workspace?.project_id);
  // The run page never edits, so it never offers or starts an editor session.
  const canEdit =
    presentation === "workbench" &&
    entitlements.has("app.write") &&
    entitlements.has("app.ide.session");
  const [review, setReview] = useState<WritebackReview | null>(null);
  const loadedId = workspace?.id;
  const loadedRevision = workspace?.revision;
  // Only an editor sees where edits are written, and the app never waits for it.
  useEffect(() => {
    if (!canEdit || !loadedId || loadedRevision === undefined) return;
    const controller = new AbortController();
    fetchAppWorkspace(loadedId, controller.signal)
      .then((full) => {
        if (!controller.signal.aborted) setReview(full.writeback_review ?? null);
      })
      .catch((reviewError: unknown) => {
        if (!controller.signal.aborted)
          console.warn("App writeback review could not be loaded", reviewError);
      });
    return () => controller.abort();
  }, [canEdit, loadedId, loadedRevision]);
  const [ideCoordinator] = useState(
    () => new AppIdeSessionCoordinator(createAppIdeSession, closeAppIdeSession),
  );
  const ideSession: AppIdeSession | null = activeIdeSession?.session ?? null;
  const ideRequestRef = useRef<string | null>(null);
  const {
    build,
    runId,
    runRevision,
    runSteps,
    previewErrors,
    previewFailedToOpen,
    previewStatus,
    runtimeContext,
    setRuntimeContext,
    invalidateBuild,
    runLoadedWorkspace,
    runSavedWorkspace,
    runLatestRevision,
    handlePreviewDiagnostics,
    handlePreviewError,
    handlePreviewReady,
  } = useAppWorkspacePreviewBuild({ workspaceId, setWorkspace, setView });

  const load = useCallback(
    async (signal?: AbortSignal): Promise<boolean> => {
      if (!workspaceId) return false;
      setLoading(true);
      setError(null);
      invalidateBuild();
      try {
        const next = await fetchAppWorkspaceSource(workspaceId, signal);
        if (signal?.aborted) return false;
        if (expectedProjectId && next.project_id !== expectedProjectId) {
          throw new Error(defineSourceText("App not found in this project."));
        }
        setWorkspace(next);
        onNameLoaded?.(next.name);
        void runLoadedWorkspace(next);
        return true;
      } catch (loadError) {
        if ((loadError as { name?: string } | null)?.name === "AbortError")
          return false;
        setError(
          loadError instanceof Error
            ? loadError.message
            : defineSourceText("Unable to load the React app workspace."),
        );
        return false;
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [expectedProjectId, invalidateBuild, onNameLoaded, runLoadedWorkspace, workspaceId],
  );

  useEffect(() => {
    const controller = new AbortController();
    queueMicrotask(() => {
      if (!controller.signal.aborted) void load(controller.signal);
    });
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (!workspaceId || !workspaceAvailable || !canEdit || view !== "code") return;
    const requestKey = `${workspaceId}:${ideSessionGeneration}`;
    if (ideRequestRef.current === requestKey) return;
    ideRequestRef.current = requestKey;
    let active = true;
    queueMicrotask(() => {
      if (!active) return;
      setActiveIdeSession(null);
      setIdeLoading(true);
      setIdeReady(false);
      setIdeFrameLoaded(false);
      setIdeError(null);
      void ideCoordinator
        .replace(workspaceId)
        .then((next) => {
          if (!active || !next) {
            if (!active) ideRequestRef.current = null;
            return;
          }
          setActiveIdeSession(next);
        })
        .catch((sessionError: unknown) => {
          ideRequestRef.current = null;
          if (!active) return;
          setIdeLoading(false);
          setIdeError(
            appIdeErrorMessage(sessionError, "Unable to start the app editor."),
          );
        });
    });
    return () => {
      active = false;
    };
  }, [
    canEdit,
    ideCoordinator,
    ideSessionGeneration,
    view,
    workspaceAvailable,
    workspaceId,
  ]);

  useEffect(
    () => () => {
      void ideCoordinator.stop();
    },
    [ideCoordinator],
  );

  useEffect(() => {
    if (!activeIdeSession) return;
    const controller = new AbortController();
    queueMicrotask(() => {
      if (controller.signal.aborted) return;
      setIdeLoading(true);
      setIdeReady(false);
      setIdeError(null);
      void pollAppIdeSessionReady({
        signal: controller.signal,
        read: (signal) =>
          fetchAppIdeSessionStatus(
            activeIdeSession.workspaceId,
            activeIdeSession.session.id,
            signal,
          ),
      })
        .then((status) => {
          if (controller.signal.aborted) return;
          setIdeLoading(false);
          setIdeReady(true);
          if (status.expires_at !== activeIdeSession.session.expires_at) {
            setActiveIdeSession({
              ...activeIdeSession,
              session: {
                ...activeIdeSession.session,
                expires_at: status.expires_at,
                workspace_revision: status.workspace_revision,
              },
            });
          }
        })
        .catch((readinessError: unknown) => {
          if (
            controller.signal.aborted ||
            (readinessError as { name?: unknown } | null)?.name === "AbortError"
          ) {
            return;
          }
          const failure = appIdeSaveFailure(readinessError);
          setIdeLoading(false);
          setIdeReady(false);
          if (failure.restartSession) {
            setActiveIdeSession(null);
            setIdeError(
              defineSourceText("The app editor session ended. Restart it to continue editing."),
            );
          } else {
            setIdeError(
              appIdeErrorMessage(
                readinessError,
                "The app editor is still starting.",
              ),
            );
          }
        });
    });
    return () => controller.abort();
  }, [activeIdeSession, ideReadinessGeneration]);

  useEffect(() => {
    if (!ideSession) return;
    const timeout = window.setTimeout(() => {
      setActiveIdeSession(null);
      setIdeReady(false);
      setIdeLoading(false);
      setIdeError(
        defineSourceText("The app editor session expired. Restart it to continue editing."),
      );
    }, ideSessionExpiryDelay(ideSession.expires_at));
    return () => window.clearTimeout(timeout);
  }, [ideSession]);

  useEffect(() => {
    if (!activeIdeSession || !ideReady) return;
    const controller = new AbortController();
    const interval = window.setInterval(() => {
      void fetchAppIdeSessionStatus(
        activeIdeSession.workspaceId,
        activeIdeSession.session.id,
        controller.signal,
      ).catch((statusError: unknown) => {
        if (controller.signal.aborted) return;
        const failure = appIdeSaveFailure(statusError);
        if (!failure.restartSession && failure.kind !== "unknown") return;
        if (statusError instanceof TypeError) return;
        window.clearInterval(interval);
        setActiveIdeSession(null);
        setIdeReady(false);
        setIdeFrameLoaded(false);
        setIdeLoading(false);
        setIdeError(
          defineSourceText("Your access to the app editor must be checked again. Restart it to continue."),
        );
      });
    }, IDE_AUTHORIZATION_REFRESH_MS);
    return () => {
      controller.abort();
      window.clearInterval(interval);
    };
  }, [activeIdeSession, ideReady]);

  const saveSession = useCallback(
    async (notify: boolean): Promise<AppWorkspaceRead | null> => {
      if (!workspace || !activeIdeSession || !ideReady || saving) {
        return null;
      }
      setSaving(true);
      try {
        const saved = await saveActiveAppIdeSession(
          activeIdeSession,
          saveAppIdeSession,
        );
        if (saved.revision !== workspace.revision) invalidateBuild();
        setWorkspace(saved);
        if (notify) toast.success(i18nT("App source saved"));
        return saved;
      } catch (saveError) {
        const failure = appIdeSaveFailure(saveError);
        if (failure.restartSession) {
          setActiveIdeSession(null);
          setIdeReady(false);
          setIdeLoading(false);
          setIdeError(
            failure.kind === "expired"
              ? defineSourceText("The app editor session expired. Restart it to continue editing.")
              : defineSourceText("The app editor session ended. Restart it to continue editing."),
          );
        }
        toast.error(i18nT(failure.message));
        return null;
      } finally {
        setSaving(false);
      }
    },
    [activeIdeSession, i18nT, ideReady, invalidateBuild, saving, workspace],
  );

  const reload = useCallback(() => {
    if (
      ideSession &&
      !window.confirm(
        i18nT("{value0} Close the editor and reload?", {
          value0: i18nT(ACTIVE_EDITOR_RELOAD_MESSAGE),
        }),
      )
    ) {
      return false;
    }
    void load().then((loaded) => {
      if (loaded) setIdeSessionGeneration((current) => current + 1);
    });
    return true;
  }, [i18nT, ideSession, load]);

  const run = useCallback(async () => {
    if (!workspace) return;
    if (view === "preview") {
      await runLatestRevision();
      return;
    }
    await runSavedWorkspace(() => saveSession(false));
  }, [runLatestRevision, runSavedWorkspace, saveSession, view, workspace]);

  const runRequestedRevision = useAppPreviewRunRequests({
    workspaceId,
    // The claim route needs app.write only; an editor without IDE sessions
    // still runs the revisions the agent asks for.
    enabled:
      workspaceAvailable &&
      presentation === "workbench" &&
      entitlements.has("app.write"),
    run: runLatestRevision,
  });

  useAppWorkspaceAgentBridge({
    workspaceId,
    projectId: workspace?.project_id ?? null,
    workspaceAvailable,
    view,
    buildStatus: build.status,
    previewStatus,
    previewErrorCount: previewErrors.length,
    runtimeContext,
    editorSessionActive: Boolean(ideSession),
    reload,
    run: runRequestedRevision,
    reloadBlockedMessage: i18nT(ACTIVE_EDITOR_RELOAD_MESSAGE),
    setView,
    commandRef,
    contextRef,
    refreshRef,
    pushSnapshot,
  });

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-destructive">
        {i18nT("No app workspace selected.")}
      </div>
    );
  }
  if (loading) {
    return <AppWorkspaceLoadingSkeleton />;
  }
  if (error || !workspace) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-sm text-destructive">
        <p>{error ?? i18nT("React app workspace was not found.")}</p>
        <button
          type="button"
          className="text-xs underline"
          onClick={() => void load()}
        >
          {i18nT("Retry")}
        </button>
      </div>
    );
  }
  return (
    <AppWorkspaceWorkbench
      workspace={{ ...workspace, writeback_review: review }}
      presentation={presentation}
      ideSession={ideSession}
      ideLoading={ideLoading}
      ideReady={ideReady && ideFrameLoaded}
      ideError={ideError}
      colorScheme={colorScheme}
      tone={tone}
      view={view}
      build={build}
      runId={runId}
      runRevision={runRevision}
      runSteps={runSteps}
      previewFailedToOpen={previewFailedToOpen}
      previewReady={previewStatus === "ready"}
      onPreviewDiagnostics={handlePreviewDiagnostics}
      onPreviewContext={setRuntimeContext}
      saving={saving}
      canEdit={canEdit}
      onViewChange={setView}
      onRetryIde={() => setIdeSessionGeneration((current) => current + 1)}
      onRetryIdeReady={() =>
        setIdeReadinessGeneration((current) => current + 1)
      }
      onIdeFrameLoad={() => setIdeFrameLoaded(true)}
      onIdeFrameError={() => {
        setIdeFrameLoaded(false);
        setIdeError(defineSourceText("The app editor could not load in this browser."));
      }}
      onSave={() => void saveSession(true)}
      onReload={reload}
      onRun={() => void run()}
      onPreviewError={handlePreviewError}
      onPreviewReady={handlePreviewReady}
      onPrivateDependenciesMoved={() => void runLatestRevision()}
    />
  );
}
