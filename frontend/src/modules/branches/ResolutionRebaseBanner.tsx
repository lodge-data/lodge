import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { BranchResolutionRun } from "./api";
import { REBASE_ACTIVE } from "./useResolutionRebase";

/**
 * Shown when Check & merge failed because the branch's identity resolution
 * does not build on Main's current revision. Rebase rebuilds it on Main
 * (Main's merges kept, the branch's own merges replayed), then the branch can
 * merge again.
 */
export function ResolutionRebaseBanner({
  rebase,
  error,
  busy,
  readOnly,
  onRebase,
}: {
  rebase: BranchResolutionRun | undefined;
  error: string | undefined;
  busy: boolean;
  readOnly: boolean;
  onRebase: () => void;
}) {
  const { t } = useI18n();
  const active = Boolean(rebase && REBASE_ACTIVE.has(rebase.status));
  const done = rebase?.status === "completed";
  const ended = Boolean(rebase && !active && !done);
  let message: string;
  if (done) {
    message = t(
      "The branch's resolution now builds on Main's current revision. Choose Check & merge again.",
    );
  } else if (active) {
    message = t("Rebasing the branch's resolution onto Main…");
  } else if (ended) {
    message = t("The rebase did not finish: {value0}", {
      value0: rebase?.error_text || t("no reason was given"),
    });
  } else {
    message = t(
      "Main resolved again after this branch did, or a repair rebuilt the branch's graph. Rebase the branch's resolution onto Main, then merge.",
    );
  }
  const action =
    !readOnly && !active && !done ? (
      <Button
        size="sm"
        variant="outline"
        className="h-6 shrink-0"
        disabled={busy}
        onClick={onRebase}
      >
        {ended ? t("Retry rebase") : t("Rebase resolution")}
      </Button>
    ) : null;
  return (
    <div
      role={done || active ? "status" : "alert"}
      className="flex shrink-0 items-start gap-2 border-b bg-amber-500/12 px-3 py-1.5 text-caption"
    >
      <p className="min-w-0 flex-1 break-words">
        {message}
        {error ? <span className="block text-destructive">{error}</span> : null}
      </p>
      {action}
    </div>
  );
}
