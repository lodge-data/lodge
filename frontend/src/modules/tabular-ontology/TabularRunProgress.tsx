import { IconPlayerStop } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { TabularOntologyRun } from "./api";
import {
  isTerminal,
  phaseProgressDetail,
  progressFraction,
  stageLabel,
} from "./materializationProgress";

export function TabularRunProgress({
  run,
  onCancel,
  stopping = false,
}: {
  run: TabularOntologyRun;
  onCancel: () => void;
  stopping?: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const fraction = progressFraction(run);
  const active = !isTerminal(run);
  return (
    <div
      data-testid="materialization-progress"
      className="mt-2 w-full space-y-1 rounded border border-border bg-muted/20 p-2"
    >
      <div className="flex items-center gap-2 text-caption">
        <span className="font-medium">{stageLabel(run)}</span>
        <span className="tabular-nums text-muted-foreground">
          {phaseProgressDetail(run)}
        </span>
        {(run.cancel_requested_at || stopping) && active ? (
          <span className="ml-auto text-muted-foreground">
            {i18nT("Stopping…")}
          </span>
        ) : active ? (
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="ml-auto h-6 px-1.5 text-muted-foreground"
            onClick={onCancel}
            aria-label={i18nT("Cancel materialization")}
          >
            <IconPlayerStop className="h-3.5 w-3.5" />
            {i18nRich("Cancel")}
          </Button>
        ) : null}
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded bg-border">
        <div
          className={
            fraction === null
              ? "h-full w-1/3 animate-pulse bg-primary/60"
              : "h-full bg-primary transition-[width]"
          }
          style={
            fraction === null ? undefined : { width: `${fraction * 100}%` }
          }
        />
      </div>
      {run.error ? (
        <p className="text-caption text-destructive">{run.error}</p>
      ) : null}
    </div>
  );
}
