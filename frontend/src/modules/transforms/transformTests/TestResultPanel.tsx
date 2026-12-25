import type { TransformTestRead } from "../api";
import { OutcomeBadge } from "./OutcomeBadge";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function TestResultPanel({ result }: { result: TransformTestRead }) {
  const { t: i18nT } = useI18n();
  const showComparison =
    result.last_outcome === "fail" && result.last_actual_output !== null;

  return (
    <div className="flex flex-col gap-2 rounded border bg-muted/40 p-3 text-xs">
      <div className="flex items-center gap-2">
        <OutcomeBadge outcome={result.last_outcome} />
        {result.last_run_at && (
          <span className="text-muted-foreground">
            {new Date(result.last_run_at).toLocaleString(getActiveLocale())}
          </span>
        )}
      </div>
      {result.last_error && (
        <pre className="overflow-auto rounded bg-destructive/10 p-2 text-destructive whitespace-pre-wrap break-all">
          {result.last_error}
        </pre>
      )}
      {showComparison && (
        <div className="grid gap-2 md:grid-cols-2">
          <div className="flex min-w-0 flex-col gap-1">
            <span className="font-medium text-muted-foreground">
              {i18nT("Expected output")}
            </span>
            <JsonBlock value={result.expected_output} />
          </div>
          <div className="flex min-w-0 flex-col gap-1">
            <span className="font-medium text-muted-foreground">
              {i18nT("Actual output")}
            </span>
            <JsonBlock value={result.last_actual_output} />
          </div>
        </div>
      )}
    </div>
  );
}

function JsonBlock({ value }: { value: unknown }) {
  return (
    <pre className="max-h-80 overflow-auto rounded bg-background p-2 whitespace-pre-wrap break-words">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
