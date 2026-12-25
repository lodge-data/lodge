import { IconPlayerPlay } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type { ModelAsset, ModelRun, ModelVersion } from "./api";
import { ModelRunsTable } from "./ModelRunsTable";

/** Overview of a video events model: what goes in, what comes out, what is approved. */
export function VideoModelOverview({
  model,
  versions,
  runs,
}: {
  model: ModelAsset;
  versions: ModelVersion[];
  runs: ModelRun[];
}) {
  const { t: i18nT } = useI18n();
  const approved = versions.filter((row) => row.state === "approved");
  const latest = approved[0] ?? null;
  const takesContext = Boolean(latest?.input_schema?.inputs?.context);
  const lastSuccess = runs.find((run) => run.status === "succeeded") ?? null;
  return (
    <div className="h-full overflow-auto p-3 text-xs" data-testid="video-model-overview">
      <dl className="grid max-w-3xl grid-cols-[10rem_minmax(0,1fr)] gap-y-1.5">
        <dt className="text-muted-foreground">{i18nT("Reads")}</dt>
        <dd>
          {takesContext
            ? i18nT("A project video, plus an optional supporting table")
            : i18nT("A project video")}
        </dd>
        <dt className="text-muted-foreground">{i18nT("Produces")}</dt>
        <dd>{i18nT("A table of events found in the video")}</dd>
        <dt className="text-muted-foreground">{i18nT("Runs on")}</dt>
        <dd>{i18nT("A GPU runner your team operates")}</dd>
        <dt className="text-muted-foreground">{i18nT("Approved version")}</dt>
        <dd>
          {latest
            ? i18nT("Version {value0}", { value0: latest.version })
            : i18nT("None to show. Upload a bundle and approve it under Versions.")}
        </dd>
        <dt className="text-muted-foreground">{i18nT("Last result")}</dt>
        <dd>
          {lastSuccess?.completed_at ? formatDateTime(lastSuccess.completed_at) : "—"}
        </dd>
      </dl>
      <section className="mt-4 max-w-3xl border-t pt-2">
        <h3 className="font-semibold">{i18nT("Purpose")}</h3>
        <p className="mt-1 text-muted-foreground">
          {model.description || i18nT("No description has been recorded.")}
        </p>
      </section>
    </div>
  );
}

/** Runs of a video events model, with the action that starts one. */
export function VideoModelRuns({
  projectId,
  runs,
  canRun,
  onRun,
  onChanged,
}: {
  projectId: string;
  runs: ModelRun[];
  canRun: boolean;
  onRun: () => void;
  onChanged: (run: ModelRun) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="grid gap-2">
      <div className="flex h-7 items-center justify-end">
        <Button size="sm" disabled={!canRun} onClick={onRun} data-testid="run-on-video">
          <IconPlayerPlay className="h-3.5 w-3.5" />
          {i18nT("New run")}
        </Button>
      </div>
      <ModelRunsTable projectId={projectId} runs={runs} onChanged={onChanged} />
    </div>
  );
}
