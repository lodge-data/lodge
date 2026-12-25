import {
  IconChevronLeft,
  IconChevronRight,
  IconGitCommit,
  IconRefresh,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { ErrorNote } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n, getActiveLocale } from "@/lib/i18n";
import { branchApi, type ProjectBranchCommit } from "./api";

export function BranchHistory({
  branchId,
  selected,
  onSelect,
  revision,
}: {
  branchId: string;
  selected: string;
  onSelect: (id: string) => void;
  revision: string;
}) {
  const { t } = useI18n();
  const [offset, setOffset] = useState(0);
  const [commits, setCommits] = useState<ProjectBranchCommit[]>([]);
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(undefined);
      void branchApi
        .commits(branchId, offset, controller.signal)
        .then((next) => {
          if (!controller.signal.aborted) setCommits(next);
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted)
            setError(
              error instanceof Error
                ? error.message
                : t("Commit history could not be loaded"),
            );
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 0);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [branchId, offset, retry, revision, t]);
  return (
    <section
      aria-label={t("Commit history")}
      className="max-h-60 shrink-0 overflow-y-auto border-b bg-surface-sunken text-label"
    >
      {error ? (
        <div className="p-2">
          <ErrorNote
            action={
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setRetry((value) => value + 1)}
              >
                <IconRefresh size={14} />
                {t("Retry")}
              </Button>
            }
          >
            {error}
          </ErrorNote>
        </div>
      ) : null}
      {loading ? (
        <SkeletonRows label={t("Loading commits…")} count={3} />
      ) : (
        commits.map((commit) => (
          <button
            key={commit.id}
            type="button"
            aria-pressed={selected === commit.id}
            className="flex w-full items-start gap-3 border-b border-border/60 px-3 py-2.5 text-left transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring aria-pressed:bg-surface-selected"
            onClick={() => onSelect(commit.id)}
          >
            <IconGitCommit
              size={16}
              className="mt-0.5 shrink-0 text-muted-foreground"
              aria-hidden
            />
            <span className="flex min-w-0 flex-1 flex-col gap-0.5 @min-[600px]:flex-row @min-[600px]:gap-3">
              <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">
                {commit.message}
              </span>
              <time
                className="max-w-full shrink-0 text-caption text-muted-foreground"
                dateTime={commit.created_at}
              >
                {new Date(commit.created_at).toLocaleString(getActiveLocale())}
              </time>
            </span>
          </button>
        ))
      )}
      {!loading && !error && !commits.length ? (
        <p className="px-3 py-2 text-muted-foreground">
          {t("No commits on this page.")}
        </p>
      ) : null}
      <div className="flex items-center justify-end gap-1 px-2 py-1">
        <IconAction
          size="compact"
          label={t("Previous commits")}
          disabled={!offset || loading}
          onClick={() => setOffset((value) => Math.max(0, value - 25))}
        >
          <IconChevronLeft size={18} />
        </IconAction>
        <IconAction
          size="compact"
          label={t("Next commits")}
          disabled={loading || commits.length < 25}
          onClick={() => setOffset((value) => value + 25)}
        >
          <IconChevronRight size={18} />
        </IconAction>
      </div>
    </section>
  );
}
