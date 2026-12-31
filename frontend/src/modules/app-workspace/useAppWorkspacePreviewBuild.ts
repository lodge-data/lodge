import {
  useCallback,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import type { WorkspaceCommandResult } from "@/modules/research-agent/workspaceCommandTypes";
import { compileAppSourceCached } from "./appCompileCache";
import {
  loadAndCompileAppWorkspace,
  saveAndCompileAppWorkspace,
} from "./appIdeRun";
import { fetchAppWorkspaceSource, reportAppDiagnostics } from "./api";
import type { AppPreviewDiagnostics, AppPreviewStep } from "./appPreviewProtocol";
import type { AppRuntimeContext } from "./appRuntimeContext";
import type { AppPreviewStatus } from "./appWorkspaceModel";
import type {
  AppBuildState,
  AppCompileResult,
  AppWorkbenchView,
  AppWorkspaceRead,
} from "./types";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";

const MAX_PREVIEW_ERRORS = 40;
const MAX_PREVIEW_ERROR_BYTES = 512 * 1024;
const PREVIEW_ERROR_LIMIT_MESSAGE =
  defineText("Additional preview errors were rejected after the diagnostic limit was reached.");

export function useAppWorkspacePreviewBuild({
  workspaceId,
  setWorkspace,
  setView,
}: {
  workspaceId: string | null;
  setWorkspace: Dispatch<SetStateAction<AppWorkspaceRead | null>>;
  setView: Dispatch<SetStateAction<AppWorkbenchView>>;
}) {
  const { t: i18nT } = useI18n();
  const [build, setBuild] = useState<AppBuildState>({ status: "idle" });
  const [runId, setRunId] = useState(0);
  const [runRevision, setRunRevision] = useState<number | null>(null);
  const [runSteps, setRunSteps] = useState<AppPreviewStep[]>([]);
  const [previewErrors, setPreviewErrors] = useState<string[]>([]);
  const [previewOpened, setPreviewOpened] = useState(false);
  const [previewStatus, setPreviewStatus] =
    useState<AppPreviewStatus>("not_run");
  const [runtimeContext, setRuntimeContext] = useState<AppRuntimeContext>({});
  const buildGenerationRef = useRef(0);
  // The run now mounting only puts the app back after the agent used it.
  const restartingRef = useRef(false);

  const invalidateBuild = useCallback(() => {
    buildGenerationRef.current += 1;
    setBuild({ status: "idle" });
    setPreviewErrors([]);
    setPreviewOpened(false);
    setPreviewStatus("not_run");
    setRunRevision(null);
    setRuntimeContext({});
  }, []);

  const prepareBuild = useCallback(
    (workspace: AppWorkspaceRead, generation: number) => {
      if (buildGenerationRef.current !== generation) return false;
      setBuild({ status: "building" });
      setPreviewErrors([]);
      setPreviewOpened(false);
      setPreviewStatus("building");
      setRunRevision(workspace.revision);
      setRunSteps([]);
      restartingRef.current = false;
      setRuntimeContext({});
      setView("preview");
      return true;
    },
    [setView],
  );

  const finishBuild = useCallback(
    (
      result: AppCompileResult,
      generation: number,
    ) => {
      if (buildGenerationRef.current !== generation) return false;
      setBuild({ status: "ready", result });
      setPreviewStatus("starting");
      setRunId((current) => current + 1);
      return true;
    },
    [],
  );

  const failBuild = useCallback(
    (error: unknown, generation: number, revision: number | null) => {
      if (buildGenerationRef.current !== generation) {
        return "The preview run was superseded.";
      }
      const message =
        error instanceof Error ? error.message : defineSourceText("App build failed.");
      setBuild({ status: "error", message });
      setPreviewStatus("error");
      if (workspaceId && revision !== null) {
        void reportAppDiagnostics(workspaceId, {
          revision,
          build_status: "error",
          preview_status: "error",
          build_error: message,
          build_warnings: [],
          runtime_errors: [],
          console: [],
          rendered: null,
          screenshot: null,
        }).catch(() => {});
      }
      return message;
    },
    [workspaceId],
  );

  // Saving a new revision clears the preview of the old one, so a run claims
  // its build only once its save is done. Claimed before the save, the
  // save's own clearing would cancel the run and leave the app "Not run".
  const runSavedWorkspace = useCallback(
    async (save: () => Promise<AppWorkspaceRead | null>) => {
      let generation: number | null = null;
      let revision: number | null = null;
      try {
        const result = await saveAndCompileAppWorkspace({
          save,
          compile: compileAppSourceCached,
          onSaved: (saved) => {
            generation = buildGenerationRef.current + 1;
            buildGenerationRef.current = generation;
            revision = saved.revision;
            return prepareBuild(saved, generation);
          },
        });
        if (result && generation !== null) finishBuild(result, generation);
      } catch (error) {
        failBuild(error, generation ?? buildGenerationRef.current, revision);
      }
    },
    [failBuild, finishBuild, prepareBuild],
  );

  const runLoadedWorkspace = useCallback(
    async (loaded: AppWorkspaceRead): Promise<WorkspaceCommandResult> => {
      const generation = buildGenerationRef.current + 1;
      buildGenerationRef.current = generation;
      try {
        if (!prepareBuild(loaded, generation)) {
          return {
            ok: false,
            message: i18nT("The preview run was superseded."),
          };
        }
        const compiled = await compileAppSourceCached(
          loaded.source_files,
          loaded.dependencies,
        );
        if (!finishBuild(compiled, generation)) {
          return {
            ok: false,
            message: i18nT("The preview run was superseded."),
          };
        }
        return { ok: true };
      } catch (error) {
        return {
          ok: false,
          message: failBuild(error, generation, loaded.revision),
        };
      }
    },
    [failBuild, finishBuild, i18nT, prepareBuild],
  );

  const runLatestRevision = useCallback(
    async (
      expectedRevision?: number,
      steps: AppPreviewStep[] = [],
    ): Promise<WorkspaceCommandResult> => {
      if (!workspaceId) {
        return { ok: false, message: i18nT("No app workspace is active.") };
      }
      const generation = buildGenerationRef.current + 1;
      buildGenerationRef.current = generation;
      let revision: number | null = null;
      try {
        const compiled = await loadAndCompileAppWorkspace({
          expectedRevision,
          load: () => fetchAppWorkspaceSource(workspaceId),
          compile: compileAppSourceCached,
          onLoaded: (latest) => {
            revision = latest.revision;
            if (!prepareBuild(latest, generation)) return false;
            // The steps were written for the screens of the version asked for.
            const sameVersion =
              expectedRevision === undefined || latest.revision === expectedRevision;
            setRunSteps(sameVersion ? steps : []);
            setWorkspace(latest);
            return true;
          },
        });
        if (!compiled || !finishBuild(compiled.result, generation)) {
          return {
            ok: false,
            message: i18nT("The preview run was superseded."),
          };
        }
        return { ok: true };
      } catch (error) {
        return {
          ok: false,
          message: failBuild(error, generation, revision),
        };
      }
    },
    [failBuild, finishBuild, i18nT, prepareBuild, setWorkspace, workspaceId],
  );

  const handlePreviewDiagnostics = useCallback(
    (revision: number, diagnostics: AppPreviewDiagnostics) => {
      // "Ready" means the code loaded. An app that crashes on its first render
      // leaves nothing on screen, which only the settled result can tell.
      if (diagnostics.rendered?.element_count === 0) setPreviewOpened(false);
      // The restart's first screen must not replace the report of the screen
      // the agent asked to see.
      if (restartingRef.current) {
        restartingRef.current = false;
        return;
      }
      if (runSteps.length > 0) {
        // The frame the agent clicked through stays read-only. The person gets
        // a fresh one, on its first screen, that saves as usual.
        restartingRef.current = true;
        setRunSteps([]);
        setRunId((current) => current + 1);
      }
      if (!workspaceId) return;
      void reportAppDiagnostics(workspaceId, {
        revision,
        build_status: build.status,
        preview_status: previewStatus,
        build_error: build.status === "error" ? build.message : null,
        build_warnings: build.status === "ready" ? build.result.warnings : [],
        runtime_errors: previewErrors,
        console: diagnostics.console,
        rendered: diagnostics.rendered,
        embedded_networks: diagnostics.embeddedNetworks ?? [],
        steps: diagnostics.steps ?? [],
        screenshot: diagnostics.screenshot,
      }).catch(() => {});
    },
    [build, previewErrors, previewStatus, runSteps, workspaceId],
  );

  const handlePreviewError = useCallback((message: string) => {
    // For whoever builds the app. The people using it see the app's own
    // messages, and the agent reads these from the reported diagnostics.
    console.error(message);
    const limitMessage = i18nT(PREVIEW_ERROR_LIMIT_MESSAGE);
    setPreviewStatus("error");
    setPreviewErrors((current) => {
      if (current.includes(limitMessage)) return current;
      const bytes = new TextEncoder().encode(
        `${current.join("\n")}${message}`,
      ).byteLength;
      if (
        current.length >= MAX_PREVIEW_ERRORS ||
        bytes > MAX_PREVIEW_ERROR_BYTES
      ) {
        return [...current, limitMessage];
      }
      return [...current, message];
    });
  }, [i18nT]);

  const handlePreviewReady = useCallback(() => {
    setPreviewOpened(true);
    setPreviewStatus("ready");
  }, []);

  return {
    build,
    runId,
    runRevision,
    runSteps,
    previewErrors,
    previewFailedToOpen: previewErrors.length > 0 && !previewOpened,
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
  };
}
