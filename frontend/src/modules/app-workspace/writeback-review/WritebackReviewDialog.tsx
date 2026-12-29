import {
  IconCircleCheck,
  IconInfoCircle,
  IconSearch,
} from "@tabler/icons-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import {
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";

import { FieldRow, type FieldActions } from "./FieldRow";
import { FixSteps } from "./FixSteps";
import { searchFields, sortedSources } from "./model";
import { ReviewFlow } from "./ReviewFlow";
import { SendList } from "./SendList";
import { FieldFix, SourceDetail, SourceList } from "./SourceViews";
import type { WritebackField, WritebackReview, WritebackSource } from "./types";
import { useReviewHeadline } from "./useReviewText";

type View =
  | { kind: "list" }
  | { kind: "source"; sourceKey: string }
  | { kind: "fix"; sourceKey: string; fieldKey: string };

/**
 * The write-back review, one size in every state: per original source, the
 * fields this app edits from it, whether each edit gets back there, and the
 * fix. Fixes save in place and the review reloads, so a row turns green
 * without reopening.
 */
export function WritebackReviewDialog({
  review,
  projectId,
  reload,
}: {
  review: WritebackReview;
  projectId: string;
  reload: () => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [view, setView] = useState<View>({ kind: "list" });
  const [query, setQuery] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  // Each view opens at its top, not at the scroll position of the one before.
  useLayoutEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 0;
  }, [view]);
  const { summary, steps, title, detail } = useReviewHeadline(review);
  const sources = sortedSources(review);
  const source =
    view.kind === "list"
      ? undefined
      : sources.find((s) => s.key === view.sourceKey);
  const field =
    view.kind === "fix"
      ? source?.fields.find((f) => f.key === view.fieldKey)
      : undefined;

  // Permission is granted in another tab; coming back shows the result.
  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState === "visible") void reload();
    };
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [reload]);

  const actions: FieldActions = {
    projectId,
    canConfigure: review.can_configure,
    onFix: (from: WritebackSource, target: WritebackField) =>
      setView({ kind: "fix", sourceKey: from.key, fieldKey: target.key }),
  };
  const results = searchFields(review, query);

  let body;
  if (view.kind === "fix" && source && field) {
    body = (
      <FieldFix
        source={source}
        field={field}
        onBack={() => setView({ kind: "source", sourceKey: source.key })}
        onSaved={() => {
          void reload();
          setView({ kind: "source", sourceKey: source.key });
        }}
      />
    );
  } else if (view.kind !== "list" && source) {
    body = (
      <SourceDetail
        source={source}
        actions={actions}
        onBack={() => setView({ kind: "list" })}
      />
    );
  } else if (query.trim()) {
    body = results.length ? (
      <ul
        className="divide-y rounded-xl border"
        aria-label={i18nT("Matching fields")}
      >
        {results.map(({ source: from, field: match }) => (
          <FieldRow
            key={`${from.key}-${match.key}`}
            field={match}
            source={from}
            actions={actions}
            showSource
          />
        ))}
      </ul>
    ) : (
      <p className="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">
        {i18nT("No source or field matches “{value0}”.", {
          value0: query.trim(),
        })}
      </p>
    );
  } else {
    body = (
      <div className="space-y-4">
        {steps.count ? <FixSteps steps={steps} actions={actions} /> : null}
        {sources.length ? (
          <section className="space-y-2">
            <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
              {i18nT("Sources")}
            </h3>
            <SourceList
              sources={sources}
              onOpen={(from) =>
                setView({ kind: "source", sourceKey: from.key })
              }
            />
          </section>
        ) : (
          <p className="flex items-center gap-2 rounded-xl border border-dashed p-6 text-sm text-muted-foreground">
            <IconCircleCheck
              size={18}
              aria-hidden
              className="shrink-0 text-emerald-600"
            />
            {i18nT("Nothing this app edits comes from a connected source.")}
          </p>
        )}
        {review.sends?.length ? <SendList sends={review.sends} /> : null}
      </div>
    );
  }

  return (
    <DialogContent
      data-testid="writeback-review"
      className="flex h-[min(40rem,calc(100dvh-2rem))] w-[calc(100vw-1rem)] max-w-2xl flex-col gap-0 overflow-hidden p-0 [overflow-wrap:anywhere]"
    >
      <DialogHeader className="shrink-0 gap-1 border-b px-4 pt-4 pb-3 pr-10 sm:px-5">
        <DialogTitle className="text-base">{title}</DialogTitle>
        <DialogDescription className="text-sm">{detail}</DialogDescription>
        {review.scope === "project" ? (
          <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
            <IconInfoCircle size={14} aria-hidden className="mt-0.5 shrink-0" />
            {i18nT(
              "Lodge could not tell which fields this app edits, so this covers every field in the project.",
            )}
          </p>
        ) : null}
      </DialogHeader>
      {review.scope === "restricted" ? (
        <div className="min-h-0 flex-1 p-5 text-sm text-muted-foreground">
          {i18nT(
            "A project administrator can open this app and see each source its edits reach, then fix the ones that don’t.",
          )}
        </div>
      ) : (
        <>
          <div className="shrink-0 space-y-3 px-4 pt-3 sm:px-5">
            <ReviewFlow sources={review.sources} summary={summary} />
            <label className="flex items-center gap-2 rounded-lg border px-3 py-1.5 focus-within:ring-1 focus-within:ring-ring">
              <IconSearch
                size={16}
                aria-hidden
                className="shrink-0 text-muted-foreground"
              />
              <input
                type="search"
                value={query}
                placeholder={i18nT("Find a source or field")}
                aria-label={i18nT("Find a source or field")}
                className="min-w-0 flex-1 bg-transparent text-sm focus:outline-none"
                onChange={(event) => {
                  setQuery(event.target.value);
                  setView({ kind: "list" });
                }}
              />
            </label>
          </div>
          <div
            ref={scroller}
            className="min-h-0 flex-1 overflow-y-auto px-4 py-3 [scrollbar-gutter:stable] sm:px-5"
          >
            {body}
          </div>
        </>
      )}
    </DialogContent>
  );
}
