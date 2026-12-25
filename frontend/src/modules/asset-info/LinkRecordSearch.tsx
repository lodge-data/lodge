import { IconCheck, IconSearch } from "@tabler/icons-react";
import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { linkErrorMessage, linkSearchPath } from "./linkRecordModel";

export interface LinkSearchRecord {
  id: string;
  canonical_name: string;
  entity_type: string;
}

interface SearchPage {
  results: LinkSearchRecord[];
  has_more: boolean;
  next_offset: number | null;
}

/**
 * Searches one project's records by name and alias. A project other than the
 * record's own is read on its Main. Results page with "Load more".
 */
export function LinkRecordSearch({
  projectId,
  projectName,
  kinds,
  excludeId,
  selected,
  onSelect,
}: {
  projectId: string;
  projectName: string;
  kinds: string[];
  excludeId: string;
  selected: LinkSearchRecord | null;
  onSelect: (record: LinkSearchRecord) => void;
}) {
  const { t: i18nT } = useI18n();
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<LinkSearchRecord[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const kindsKey = kinds.join(",");

  async function load(offset: number, signal?: AbortSignal) {
    setLoading(true);
    setError(null);
    try {
      const page = await apiFetch<SearchPage>(
        linkSearchPath(projectId, query.trim(), kindsKey ? kindsKey.split(",") : [], offset),
        { signal },
      );
      if (signal?.aborted) return;
      const found = page.results.filter((row) => row.id !== excludeId);
      setRows((current) => (offset === 0 ? found : [...current, ...found]));
      setNext(page.has_more ? page.next_offset : null);
    } catch (cause) {
      if (!signal?.aborted) setError(linkErrorMessage(cause));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }

  useEffect(() => {
    if (!query.trim()) {
      setRows([]);
      setNext(null);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => void load(0, controller.signal), 200);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // ``load`` reads the current query, kinds and project.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, kindsKey, projectId, excludeId]);

  return (
    <div className="space-y-2">
      <label className="relative block">
        <IconSearch
          className="pointer-events-none absolute left-2 top-2.5 size-4 text-muted-foreground"
          aria-hidden
        />
        <Input
          autoFocus
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={i18nT("Search records in {project}", {
            project: projectName,
          })}
          aria-label={i18nT("Search records in {project}", {
            project: projectName,
          })}
          className="h-9 pl-8 text-sm"
        />
      </label>
      {error ? (
        <p className="text-xs text-destructive" role="alert">
          {error}
        </p>
      ) : null}
      <div
        role="listbox"
        aria-label={i18nT("Matching records")}
        className="max-h-72 overflow-y-auto border border-border"
      >
        {loading && rows.length === 0 ? (
          <div
            role="status"
            className="space-y-1 p-2"
            aria-label={i18nT("Searching")}
          >
            {[0, 1, 2].map((index) => (
              <Skeleton key={index} className="h-7" />
            ))}
          </div>
        ) : null}
        {!loading && query.trim() && rows.length === 0 && !error ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">
            {i18nT("No matching records you can read in {project}.", {
              project: projectName,
            })}
          </p>
        ) : null}
        {!query.trim() ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">
            {i18nT("Type a name to search {project}.", { project: projectName })}
          </p>
        ) : null}
        {rows.map((row) => {
          const active = selected?.id === row.id;
          return (
            <button
              key={row.id}
              type="button"
              role="option"
              aria-selected={active}
              onClick={() => onSelect(row)}
              className={cn(
                "flex w-full items-start gap-2 border-b border-border/60 px-3 py-1.5 text-left text-sm last:border-b-0 hover:bg-surface-hover",
                active && "bg-muted",
              )}
            >
              <span className="min-w-0 flex-1 break-words">{row.canonical_name}</span>
              <span className="shrink-0 text-caption text-muted-foreground">
                {row.entity_type}
              </span>
              {active ? <IconCheck className="size-4 shrink-0" aria-hidden /> : null}
            </button>
          );
        })}
      </div>
      {next !== null ? (
        <Button
          type="button"
          variant="ghost"
          size="xs"
          disabled={loading}
          onClick={() => void load(next)}
        >
          {loading ? i18nT("Loading…") : i18nT("Load more")}
        </Button>
      ) : null}
    </div>
  );
}
