import { Button } from "@/components/ui/button";
import type { ManagedPipelineRunRead } from "@/modules/pipelines/api";
import { withheldRunText } from "@/modules/pipelines/runWithheldText";
import { getActiveLocale, useI18n } from "@/lib/i18n";

/** Shown while the canvas paints a past run instead of the live one. */
export function WorkflowViewedRunBanner({
  run,
  onBackToLatest,
}: {
  run: ManagedPipelineRunRead;
  onBackToLatest: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="flex items-center gap-2 border-b border-border bg-surface-sunken px-3 py-2 text-xs text-muted-foreground">
      {i18nRich("<tag0> Viewing run from {value0} ( {value1} ).</tag0>", {
        value0: new Date(run.created_at).toLocaleString(getActiveLocale()),
        value1: run.status,
        tag0: (chunks) => <span>{chunks}</span>,
      })}
      {run.content_withheld && (
        <span role="status">
          {withheldRunText(run.content_withheld_reason)}
        </span>
      )}
      <Button
        size="sm"
        variant="outline"
        className="h-6 px-2 text-xs"
        onClick={onBackToLatest}
      >
        {i18nT("Back to latest")}
      </Button>
    </div>
  );
}
