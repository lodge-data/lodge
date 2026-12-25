import { defineSourceText as i18nT } from "@/lib/i18n";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type Named,
  type Options,
} from "./api";
import { fieldClass } from "@/components/ui/field";
import { ErrorNote } from "@/components/ui/section";

/** A source as listed; a mapping on an open branch carries its branch name. */
export interface ListedSource extends Named {
  branch_name?: string | null;
}
export interface SourceChoice extends ListedSource {
  kind: string;
}
interface Page {
  sources: ListedSource[];
  total: number;
  offset: number;
}
export function SourcePicker({
  context,
  options,
  onPick,
  kinds,
  includeBranches = false,
}: {
  context: AccessContext;
  options: Options;
  onPick: (source: SourceChoice) => void;
  kinds?: string[];
  /** Also offer mappings on open branches (mapping kind only). */
  includeBranches?: boolean;
}) {
  const available = options.asset_kinds.filter(
    (item) => !kinds || kinds.includes(item.id),
  );
  const [kind, setKind] = useState(kinds?.[0] ?? "datatable");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [opened, setOpened] = useState(false);
  const request = useRef(0);
  const find = useCallback(
    async (offset = 0) => {
      const current = ++request.current;
      setBusy(true);
      setError("");
      try {
        const result = await accessRequest<Page>(
          context,
          `/sources?kind=${encodeURIComponent(kind)}&q=${encodeURIComponent(query)}&offset=${offset}${includeBranches ? "&branches=true" : ""}`,
        );
        if (current === request.current) setPage(result);
      } catch (failure) {
        if (current === request.current) setError(messageOf(failure));
      } finally {
        if (current === request.current) setBusy(false);
      }
    },
    [context, kind, query, includeBranches],
  );
  useEffect(() => {
    setPage(null);
    setError("");
    if (!opened) return;
    const timer = setTimeout(() => void find(), 250);
    return () => {
      clearTimeout(timer);
      request.current += 1;
    };
  }, [find, opened]);
  return (
    <div className="grid min-w-0 gap-2">
      <div className="flex min-w-0 flex-wrap gap-1.5">
        <select
          className={cn(fieldClass, "w-auto")}
          aria-label={i18nT("Source type")}
          value={kind}
          disabled={busy}
          onChange={(event) => setKind(event.target.value)}
        >
          {available.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
        <input
          className={cn(fieldClass, "flex-1")}
          aria-label={i18nT("Source name")}
          placeholder={i18nT("Source name")}
          onFocus={() => setOpened(true)}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void find();
            }
          }}
        />
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => {
            setOpened(true);
            void find();
          }}
        >
          {i18nT("Find source")}
        </Button>
      </div>
      <ErrorNote>{error}</ErrorNote>
      {page && (
        <div className="max-h-56 overflow-y-auto rounded-lg border bg-background text-meta">
          {page.sources.map((source) => (
            <button
              key={source.id}
              type="button"
              className="block w-full border-b px-3 py-2 text-left last:border-b-0 hover:bg-surface-hover focus-visible:bg-surface-hover focus-visible:outline-none"
              onClick={() => onPick({ ...source, kind })}
            >
              {source.name || i18nT("Unnamed source")}
              {source.branch_name && (
                <span className="ml-1.5 text-xs text-muted-foreground">
                  {i18nT("on branch {value0}", { value0: source.branch_name })}
                </span>
              )}
            </button>
          ))}
          {page.total === 0 && (
            <p className="px-3 py-3 text-center text-xs text-muted-foreground">
              {i18nT("No matching sources.")}
            </p>
          )}
          {page.total > 50 && (
            <div className="flex items-center gap-1 border-t p-1 text-xs text-muted-foreground">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={busy || page.offset === 0}
                onClick={() => void find(Math.max(0, page.offset - 50))}
              >
                {i18nT("Previous")}
              </Button>
              <span>
                {page.offset + 1}–{Math.min(page.total, page.offset + 50)}{" "}
                {i18nT("of")} {page.total}
              </span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={busy || page.offset + 50 >= page.total}
                onClick={() => void find(page.offset + 50)}
              >
                {i18nT("Next")}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
