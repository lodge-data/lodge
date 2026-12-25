import {
  IconDeviceFloppy,
  IconPackage,
  IconPlayerPlay,
  IconRestore,
  IconTerminal2,
} from "@tabler/icons-react";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { useI18n } from "@/lib/i18n";
import { useTheme } from "@/providers/ThemeProvider";
import { AppIdeFrame } from "@/modules/app-workspace/AppIdeFrame";
import type {
  ModelAsset,
  ModelComputeCapacity,
  ModelRun,
  ModelRunKind,
  ModelVersion,
} from "./api";
import {
  buildModelSource,
  draftRunKinds,
  fetchModelSource,
  isRevisionConflict,
  type ModelSource,
} from "./modelSourceApi";
import { ModelCodeOutput } from "./ModelCodeOutput";
import { ModelStudioSkeleton } from "./ModelStudioSkeleton";
import { ModelSourceStart } from "./ModelSourceStart";
import { useBundleJob } from "./useBundleJob";
import { useModelIdeSession } from "./useModelIdeSession";
import { useModelSource } from "./useModelSource";
import { VideoModelRunDialog } from "./VideoModelRunDialog";

interface Props {
  model: ModelAsset;
  capacity: ModelComputeCapacity | null;
  versions: ModelVersion[];
  runs: ModelRun[];
  runsLoading?: boolean;
  versionsLoading?: boolean;
  onOpenOutput?: () => void;
  onVersionBuilt: (version: ModelVersion) => void;
  onRunCreated: (run: ModelRun) => void;
}

/** The same governed VS Code workbench as apps, saving immutable model source revisions. */
export function ModelCodeWorkbench(props: Props) {
  return <ModelCodeSession key={props.model.id} {...props} />;
}

function ModelCodeSession({
  model,
  capacity,
  versions,
  runs,
  runsLoading = false,
  versionsLoading = false,
  onOpenOutput,
  onVersionBuilt,
  onRunCreated,
}: Props) {
  const { t } = useI18n();
  const { resolved: colorScheme } = useTheme();
  const state = useModelSource(model.id);
  const [restarting, setRestarting] = useState(false);
  const [busy, setBusy] = useState(false);
  const working = useRef(false);
  const buildJob = useBundleJob();
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [reloadConfirm, setReloadConfirm] = useState(false);
  const outputButton = useRef<HTMLButtonElement>(null);
  const [outputOpen, setOutputOpen] = useState(false);
  const [runDraft, setRunDraft] = useState<{
    revision: number;
    versionId: string;
    kinds: ModelRunKind[];
  } | null>(null);
  const ide = useModelIdeSession(
    model.id,
    restarting ? 0 : (state.source?.revision ?? 0),
  );
  const source = state.source;
  const base = versions.find((row) => row.id === source?.base_version_id);

  async function perform(action: (saved: ModelSource) => Promise<void>) {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    setError(null);
    try {
      const saved = await ide.save();
      state.adopt(saved);
      await action(saved);
    } catch (reason) {
      setConflict(isRevisionConflict(reason));
      setError(reason instanceof Error ? reason.message : t("Request failed"));
    } finally {
      working.current = false;
      setBusy(false);
      buildJob.reset();
    }
  }

  async function reloadSavedSource() {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    try {
      const next = await fetchModelSource(model.id);
      state.adopt(next);
      ide.reopen();
      setConflict(false);
      setError(null);
      setReloadConfirm(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("Request failed"));
    } finally {
      working.current = false;
      setBusy(false);
    }
  }

  async function build(saved: ModelSource) {
    const version = await buildModelSource(model.id, saved.revision, buildJob.track);
    onVersionBuilt(version);
    const rebased = await fetchModelSource(model.id);
    state.adopt(rebased);
    ide.reopen();
    toast.success(
      t("Version {value0} is ready to evaluate and approve", {
        value0: version.version,
      }),
    );
    return rebased;
  }

  async function run(saved: ModelSource) {
    const kinds = draftRunKinds(saved.files["lodge-model.json"]);
    if (kinds.length === 0)
      throw new Error(
        t(
          "lodge-model.json offers no evaluation or training. Add an entrypoints section.",
        ),
      );
    const draft = saved.base_version_id ? saved : await build(saved);
    if (draft.base_version_id)
      setRunDraft({
        revision: draft.revision,
        versionId: draft.base_version_id,
        kinds,
      });
  }

  if (state.loading)
    return <ModelStudioSkeleton tab="code" label={t("Loading source…")} />;
  if (state.error && !source && state.blockedRevision === null)
    return (
      <div className="flex items-center gap-2 p-3 text-xs" role="alert">
        <span className="text-destructive">{state.error}</span>
        <Button size="sm" variant="outline" onClick={state.reload}>
          {t("Retry")}
        </Button>
      </div>
    );
  if ((!source || source.revision === 0 || restarting) && versionsLoading)
    return <ModelStudioSkeleton tab="code" label={t("Loading versions…")} />;
  if (!source || source.revision === 0 || restarting)
    return (
      <ModelSourceStart
        versions={versions}
        busy={state.busy}
        error={state.error}
        replacing={Boolean(source?.revision)}
        blockedBase={state.blockedRevision !== null}
        progress={state.startJob.percent}
        stopping={state.startJob.cancelling}
        onStop={state.startJob.active ? state.startJob.stop : null}
        onCancel={source?.revision ? () => setRestarting(false) : null}
        onStart={async (origin) => {
          if (await state.start(origin)) setRestarting(false);
        }}
      />
    );

  return (
    <div
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden"
      data-testid="model-code-workbench"
    >
      <div className="flex h-8 shrink-0 items-center gap-1 border-b px-2">
        <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
          {busy
            ? buildJob.job
              ? t("Building the version… {value0}%", { value0: buildJob.percent ?? 0 })
              : t("Saving source…")
            : base
              ? t("Started from version {value0}", { value0: base.version })
              : t("Source revision {value0}", { value0: source.revision })}
        </span>
        <CompactIconButton
          label={t("Save")}
          tooltip={t("Save editor files to the model")}
          disabled={busy || !ide.ready}
          onClick={() =>
            void perform(async () => {
              toast.success(t("Source saved"));
            })
          }
        >
          <IconDeviceFloppy className="h-3.5 w-3.5" />
        </CompactIconButton>
        <CompactIconButton
          label={t("Start over")}
          tooltip={t(
            "Replace the source with a version's files or the template",
          )}
          disabled={busy || !ide.ready}
          onClick={() => void perform(async () => setRestarting(true))}
        >
          <IconRestore className="h-3.5 w-3.5" />
        </CompactIconButton>
        <CompactIconButton
          label={t("Save as version")}
          tooltip={t(
            "Build a new version from this source, to evaluate and approve",
          )}
          disabled={busy || !ide.ready || versionsLoading}
          onClick={() =>
            void perform(async (saved) => {
              await build(saved);
            })
          }
        >
          <IconPackage className="h-3.5 w-3.5" />
        </CompactIconButton>
        <CompactIconButton
          ref={outputButton}
          label={t("Toggle output")}
          aria-pressed={outputOpen}
          onClick={() => {
            if (!outputOpen) onOpenOutput?.();
            setOutputOpen((value) => !value);
          }}
        >
          <IconTerminal2 className="h-3.5 w-3.5" />
        </CompactIconButton>
        <Button
          size="sm"
          disabled={busy || !ide.ready || !capacity || versionsLoading}
          onClick={() => void perform(run)}
          data-testid="run-source"
        >
          <IconPlayerPlay className="h-3.5 w-3.5" />
          {t("Run")}
        </Button>
      </div>
      {error || state.error ? (
        <div
          className="flex shrink-0 items-center gap-2 border-b px-2 py-1 text-xs text-destructive"
          role="alert"
        >
          <span className="min-w-0 flex-1">{error ?? state.error}</span>
          {conflict ? (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => setReloadConfirm(true)}
            >
              {t("Reload saved source")}
            </Button>
          ) : null}
        </div>
      ) : null}
      <ModelCodeOutput
        open={outputOpen}
        onClose={() => {
          setOutputOpen(false);
          outputButton.current?.focus();
        }}
        runs={runs}
        runsLoading={runsLoading}
        onRunChanged={onRunCreated}
      >
        <div className="relative h-full min-h-0 min-w-0">
          {ide.session ? (
            <AppIdeFrame
              appName={model.name}
              session={ide.session}
              colorScheme={colorScheme}
              onLoad={() => undefined}
              onError={ide.frameError}
            />
          ) : null}
          {!ide.ready ? (
            <div
              className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-background/95 p-3 text-xs"
              role={ide.error ? "alert" : undefined}
            >
              {ide.error ? (
                <>
                  <span className="text-destructive">{ide.error}</span>
                  <div className="flex gap-2">
                    {ide.session ? (
                      <Button variant="outline" size="sm" onClick={ide.retry}>
                        {t("Retry connection")}
                      </Button>
                    ) : null}
                    <Button variant="outline" size="sm" onClick={ide.reopen}>
                      {t("Reopen editor")}
                    </Button>
                  </div>
                </>
              ) : (
                <>
                  <ModelStudioSkeleton tab="code" label={t("Opening editor…")} />
                </>
              )}
            </div>
          ) : null}
        </div>
      </ModelCodeOutput>
      <Dialog open={reloadConfirm} onOpenChange={setReloadConfirm}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("Reload saved source?")}</DialogTitle>
            <DialogDescription>
              {t(
                "Reloading replaces the open editor with the saved source. Copy any unsaved changes before continuing.",
              )}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => setReloadConfirm(false)}
            >
              {t("Keep editing")}
            </Button>
            <Button disabled={busy} onClick={() => void reloadSavedSource()}>
              {t("Reload saved source")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {capacity && runDraft ? (
        <VideoModelRunDialog
          model={model}
          capacity={capacity}
          versions={versions}
          open
          onOpenChange={(open) => {
            if (!open) setRunDraft(null);
          }}
          onCreated={(run) => {
            onRunCreated(run);
            setOutputOpen(true);
          }}
          draft={{
            revision: runDraft.revision,
            versionId: runDraft.versionId,
            runKinds: runDraft.kinds,
          }}
        />
      ) : null}
    </div>
  );
}
