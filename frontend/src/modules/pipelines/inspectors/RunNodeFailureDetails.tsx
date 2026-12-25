import type { ManagedPipelineRunNodeRead } from "../api";
import { AISettingsAction } from "@/components/AISettingsAction";
import { useI18n } from "@/lib/i18n";
import { safeErrorMessage } from "@/lib/errorDisplay";
import { withheldStepText } from "../runWithheldText";

export function RunNodeFailureDetails({
  runNode,
}: {
  runNode: ManagedPipelineRunNodeRead;
}) {
  const { t: i18nT } = useI18n();
  const samples = runNode.error_samples ?? [];
  const withheld = withheldStepText(runNode.content_withheld_reason);
  const hasDetails =
    samples.length > 0 ||
    Boolean(runNode.skipped_reason) ||
    Boolean(withheld) ||
    Boolean(runNode.error_code);
  if (!hasDetails) return null;

  return (
    <div className="mt-3 space-y-2">
      <AISettingsAction errorCode={runNode.error_code} />
      {withheld && (
        <div className="rounded border border-border bg-muted/40 px-3 py-2 text-label text-muted-foreground">
          {withheld}
        </div>
      )}
      {runNode.skipped_reason && (
        <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-label text-amber-900 dark:text-amber-100">
          <div className="font-medium">{i18nT("Skipped reason")}</div>
          <div className="mt-1 font-mono break-words">
            {safeErrorMessage(runNode.skipped_reason)}
          </div>
        </div>
      )}
      {samples.length > 0 && (
        <div className="max-h-96 space-y-2 overflow-auto pr-1">
          <div className="text-caption font-medium text-muted-foreground">
            {i18nT("Failure samples")}
          </div>
          {samples.map((sample, index) => (
            <FailureSample key={index} sample={sample} index={index} />
          ))}
        </div>
      )}
    </div>
  );
}

function FailureSample({
  sample,
  index,
}: {
  sample: ManagedPipelineRunNodeRead["error_samples"][number];
  index: number;
}) {
  const { t: i18nT } = useI18n();
  const metadata = [
    sample.kind ? `kind=${sample.kind}` : null,
    sample.where ? `where=${sample.where}` : null,
    sample.row_index !== undefined ? `row=${sample.row_index}` : null,
  ].filter(Boolean);

  return (
    <div className="rounded border border-red-500/30 bg-red-500/10 px-3 py-2 text-label text-red-950 dark:text-red-100">
      <div className="flex items-center gap-2">
        <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full border border-red-500/40 bg-background px-1 font-mono text-caption">
          {index + 1}
        </span>
        {metadata.length > 0 && (
          <span className="font-mono text-caption text-red-800/80 dark:text-red-100/80">
            {metadata.join(" - ")}
          </span>
        )}
      </div>
      {/* Backend error text can contain ICU-hostile braces. */}
      <div className="mt-2 whitespace-pre-wrap break-words font-mono leading-relaxed">
        {sample.message ? safeErrorMessage(sample.message) : i18nT("Step failed without a message.")}
      </div>
    </div>
  );
}
