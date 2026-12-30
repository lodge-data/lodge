import { fetchAppWorkspace } from "./api";
import { WritebackReviewButton } from "./writeback-review/WritebackReviewButton";
import {
  IconCode,
  IconDeviceFloppy,
  IconPlayerPlay,
  IconRefresh,
} from "@tabler/icons-react";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { AppIdeFrame } from "./AppIdeFrame";
import { AppPreview } from "./AppPreview";
import { AppDataLink } from "./AppDataLink";
import { AppPublishControl } from "./AppPublishControl";
import { AppTemplateUpdateControl } from "@/modules/app-templates/InstalledApps";
import { ActiveBranchesPill } from "@/modules/branches/ActiveBranchesPill";
import { AppEditorSkeleton } from "./AppWorkspaceSkeletons";
import type { AppPreviewStep } from "./appPreviewProtocol";
import type { AppPreviewDiagnostics } from "./appPreviewProtocol";
import type { AppRuntimeContext } from "./appRuntimeContext";
import type {
  AppBuildState,
  AppIdeSession,
  AppWorkbenchView,
  AppWorkspaceRead,
} from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { AppPrivateDependencies } from "./AppPrivateDependencies";

/**
 * ``workbench`` is the builder: build toolbar, editor and preview.
 * ``app`` is the run page, where people use the app itself, so only the
 * preview shows.
 */
export type AppWorkspacePresentation = "workbench" | "app";

interface AppWorkspaceWorkbenchProps {
  workspace: AppWorkspaceRead;
  presentation: AppWorkspacePresentation;
  ideSession: AppIdeSession | null;
  ideLoading: boolean;
  ideReady: boolean;
  ideError: string | null;
  colorScheme: "light" | "dark";
  tone: "neutral" | "warm";
  view: AppWorkbenchView;
  build: AppBuildState;
  runId: number;
  runRevision: number | null;
  /** What the agent does in the app on this run, before it is inspected. */
  runSteps?: AppPreviewStep[];
  /** The app reported an error and never mounted, so its frame is blank. */
  previewFailedToOpen: boolean;
  saving: boolean;
  canEdit: boolean;
  onViewChange: (view: AppWorkbenchView) => void;
  onRetryIde: () => void;
  onRetryIdeReady: () => void;
  onIdeFrameLoad: () => void;
  onIdeFrameError: () => void;
  onSave: () => void;
  onReload: () => void;
  onRun: () => void;
  onPreviewError: (message: string) => void;
  onPreviewReady: () => void;
  /** The app has mounted in its preview and has not since rebuilt or failed. */
  previewReady: boolean;
  onPreviewDiagnostics: (
    revision: number,
    diagnostics: AppPreviewDiagnostics,
  ) => void;
  onPreviewContext: (context: AppRuntimeContext) => void;
  onPrivateDependenciesMoved: () => void;
}

/** What an editor can act on: a failed build, its warnings, and data other
 *  people cannot open. Errors from the running app go to the browser console. */
function Diagnostics({
  build,
  workspace,
  onPrivateDependenciesMoved,
}: Pick<
  AppWorkspaceWorkbenchProps,
  "build" | "workspace" | "onPrivateDependenciesMoved"
>) {
  const { t: i18nT } = useI18n();
  const warnings = build.status === "ready" ? build.result.warnings : [];
  const privateDependencies = workspace.private_dependencies ?? [];
  if (
    build.status !== "error" &&
    !warnings.length &&
    !privateDependencies.length
  )
    return null;
  return (
    <div
      className="max-h-40 shrink-0 overflow-y-auto border-t border-border bg-muted/20 font-mono text-caption"
      role="alert"
    >
      <div className="border-b border-border px-2 py-1 text-caption font-medium text-muted-foreground">
        {i18nT("Problems")}
      </div>
      <div className="px-2 py-1">
        {build.status === "error" ? (
          <div className="whitespace-pre-wrap text-destructive">
            {build.message}
          </div>
        ) : null}
        {privateDependencies.length ? (
          <AppPrivateDependencies
            projectId={workspace.project_id}
            dependencies={privateDependencies}
            onMoved={onPrivateDependenciesMoved}
          />
        ) : null}
        {warnings.map((warning, index) => (
          <div
            key={`warning-${index}`}
            className="whitespace-pre-wrap text-amber-600 dark:text-amber-400"
          >
            {warning}
          </div>
        ))}
      </div>
    </div>
  );
}

export function AppWorkspaceWorkbench(props: AppWorkspaceWorkbenchProps) {
  const { t: i18nT } = useI18n();
  const {
    workspace,
    ideSession,
    ideLoading,
    ideReady,
    ideError,
    colorScheme,
    tone,
    view,
    build,
    runId,
    previewFailedToOpen,
    saving,
    canEdit,
    presentation,
  } = props;
  const builder = presentation === "workbench";
  // The run page has no editor, so a request for the code view (from the
  // agent bridge, say) still shows the app.
  const shownView: AppWorkbenchView = builder ? view : "preview";
  const buildLabel =
    build.status === "building"
      ? defineSourceText("Building")
      : build.status === "ready"
        ? defineSourceText("Ready")
        : build.status === "error"
          ? defineSourceText("Build failed")
          : defineSourceText("Not run");

  return (
    <div data-tour="app" className="flex h-full min-h-0 min-w-0 flex-col bg-background">
      {builder ? (
        <div
          data-workspace-toolbar
          className="flex h-8 shrink-0 items-center border-b border-border px-1.5"
        >
          <div className="min-w-0 flex-1" />
          {canEdit && (
            <WritebackReviewButton
              toolbar
              review={workspace.writeback_review}
              projectId={workspace.project_id}
              reload={async () =>
                (await fetchAppWorkspace(workspace.id)).writeback_review ?? null
              }
            />
          )}
          <ActiveBranchesPill
            resourceKind="app_workspace"
            resourceId={workspace.id}
          />
          <span
            className="mx-1 text-caption text-muted-foreground"
            aria-live="polite"
          >
            {buildLabel}
          </span>
          {view === "preview" && canEdit ? (
            <Button
              type="button"
              variant="ghost"
              size="xs"
              onClick={() => props.onViewChange("code")}
            >
              <IconCode /> {i18nT("Edit")}
            </Button>
          ) : view === "code" ? (
            <>
              <ShellTooltip label={defineSourceText("Save source")}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  aria-label={i18nT("Save app source")}
                  disabled={!ideSession || !ideReady || ideLoading || saving}
                  onClick={props.onSave}
                >
                  <IconDeviceFloppy />
                </Button>
              </ShellTooltip>
              <ShellTooltip label={defineSourceText("Reload saved source")}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  aria-label={i18nT("Reload app source")}
                  disabled={saving}
                  onClick={props.onReload}
                >
                  <IconRefresh />
                </Button>
              </ShellTooltip>
            </>
          ) : null}
          {canEdit ? (
            <AppTemplateUpdateControl
              projectId={workspace.project_id}
              workspaceId={workspace.id}
              onUpdated={props.onReload}
            />
          ) : null}
          <AppDataLink
            projectId={workspace.project_id}
            workspaceId={workspace.id}
            variant="icon"
          />
          <AppPublishControl
            workspaceId={workspace.id}
            projectId={workspace.project_id}
            appName={workspace.name}
            currentRevision={workspace.revision}
            colorScheme={colorScheme}
            onRenamed={props.onReload}
          />
          <Button
            type="button"
            size="xs"
            className="ml-1"
            disabled={
              build.status === "building" ||
              saving ||
              (view === "code" && (!ideReady || ideLoading || !ideSession))
            }
            onClick={props.onRun}
          >
            <IconPlayerPlay />{" "}
            {view === "preview" && build.status === "ready"
              ? i18nT("Rerun")
              : i18nT("Run")}
          </Button>
        </div>
      ) : null}

      {builder && canEdit ? (
        <section
          aria-label={i18nT("Code editor")}
          aria-hidden={view === "preview"}
          className={`relative min-h-0 min-w-0 flex-1 overflow-hidden ${
            view === "preview" ? "hidden" : ""
          }`}
        >
          {ideSession ? (
            <>
              <AppIdeFrame
                appName={workspace.name}
                session={ideSession}
                colorScheme={colorScheme}
                onLoad={props.onIdeFrameLoad}
                onError={props.onIdeFrameError}
              />
              {!ideReady && !ideError ? (
                // The iframe paints an empty background until the editor inside
                // it boots. Cover that gap with the same skeleton, so the wait
                // reads as "loading" rather than "broken".
                <div className="absolute inset-0 z-10">
                  <AppEditorSkeleton
                    label={defineSourceText("Starting app editor")}
                  />
                </div>
              ) : null}
              {ideError ? (
                <div
                  className="absolute inset-x-2 top-2 flex items-center gap-2 border border-destructive/40 bg-background/95 px-2 py-1 text-xs shadow-sm"
                  role="alert"
                >
                  <span className="min-w-0 flex-1 truncate">{ideError}</span>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={props.onRetryIdeReady}
                  >
                    {i18nT("Retry connection")}
                  </Button>
                </div>
              ) : null}
            </>
          ) : ideLoading && !ideError ? (
            // The session is coming; show the editor it will become rather than
            // a line of text, so the frame does not appear to pop in.
            <AppEditorSkeleton
              label={defineSourceText("Starting app editor")}
            />
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
              <p
                className={
                  ideError
                    ? "text-sm text-destructive"
                    : "text-sm text-muted-foreground"
                }
                role={ideError ? "alert" : undefined}
              >
                {ideError ?? i18nT("App editor is unavailable.")}
              </p>
              {ideError ? (
                <Button
                  type="button"
                  variant="outline"
                  size="xs"
                  onClick={props.onRetryIde}
                >
                  {i18nT("Restart editor")}
                </Button>
              ) : null}
            </div>
          )}
        </section>
      ) : null}

      {shownView === "preview" ? (
        <section
          aria-label={i18nT("App preview")}
          className="flex min-h-0 min-w-0 flex-1 flex-col"
        >
          {/* ``data-snapshot-ready`` tells the screenshot service the app
              has mounted, so a thumbnail shows the app, not its build. */}
          <div
            className="relative min-h-0 min-w-0 flex-1 overflow-hidden"
            data-snapshot-ready={props.previewReady ? "" : undefined}
          >
            {build.status === "ready" && props.runRevision !== null ? (
              <AppPreview
                key={`${runId}:${colorScheme}:${tone}`}
                appName={workspace.name}
                projectId={workspace.project_id}
                workspaceId={workspace.id}
                revision={props.runRevision}
                steps={props.runSteps}
                colorScheme={colorScheme}
                tone={tone}
                result={build.result}
                onError={props.onPreviewError}
                onReady={props.onPreviewReady}
                onDiagnostics={props.onPreviewDiagnostics}
                onContext={props.onPreviewContext}
              />
            ) : null}
            {build.status === "ready" && previewFailedToOpen ? (
              <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-background px-6 text-center">
                <p className="text-sm text-foreground">
                  {i18nT("This app did not open.")}
                </p>
                <Button
                  type="button"
                  variant="outline"
                  size="xs"
                  disabled={saving}
                  onClick={props.onRun}
                >
                  <IconPlayerPlay /> {i18nT("Try again")}
                </Button>
              </div>
            ) : null}
            {build.status === "ready" && props.runRevision !== null ? null : (
              <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
                <p className="text-sm text-foreground">
                  {build.status === "building"
                    ? i18nT("Building app…")
                    : builder
                      ? i18nT("Run this revision to open its preview.")
                      : i18nT("This app did not open.")}
                </p>
                {builder ? (
                  <p className="max-w-md text-xs text-muted-foreground">
                    {i18nT(
                      "Saved app code runs with your project permissions. It can read project data and invoke governed actions.",
                    )}
                  </p>
                ) : build.status !== "building" ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    disabled={saving}
                    onClick={props.onRun}
                  >
                    <IconPlayerPlay /> {i18nT("Try again")}
                  </Button>
                ) : null}
              </div>
            )}
          </div>
          {builder && canEdit ? (
            <Diagnostics
              build={build}
              workspace={workspace}
              onPrivateDependenciesMoved={props.onPrivateDependenciesMoved}
            />
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
