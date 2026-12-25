import { useOpenAsset } from "@/modules/workspace/useOpenAsset";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { IconSearch } from "@tabler/icons-react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { getSearchAssetKindMeta } from "./searchAssetMeta";
import type { AssetSearchHit } from "./api";
import { searchPaletteAssets } from "./paletteSearch";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const DEBOUNCE_MS = 200;
const RESULTS_PAGE_SIZE = 15;

// UUID v4 sub-pattern is loose-on-purpose: any UUID-shaped string
// after /projects/ qualifies. We're not validating the project,
// we're scoping the search to whichever id the URL implies.
const PROJECT_PATH_RE = /^\/projects\/([0-9a-f-]{36})(?:\/|$)/i;

/** Pull the active project id from a pathname like
 * ``/projects/<uuid>/research`` or ``/projects/<uuid>/entities/...``.
 * Returns null for admin / global routes (``/admin/*``, ``/search``,
 * ``/artifacts``, etc.) — those keep the cross-project palette
 * behavior so admins can still find anything.
 */
function activeProjectId(pathname: string): string | null {
  const match = pathname.match(PROJECT_PATH_RE);
  return match ? match[1] : null;
}

/** A text link in the palette's footer. */
function FooterLink({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
      onClick={onClick}
    >
      {label}
    </button>
  );
}

/** Cmd-K palette. Debounces the query, cancels the in-flight
 * request on every new keystroke, renders up to 15 hits, navigates
 * to the per-kind detail page on click or Enter. Falls back to
 * "Start typing to search" when the query is empty — we do NOT
 * run a match_all for blank queries (noisy + cheap-isn't-free on
 * the cluster). */
export function CommandPalette({ open, onOpenChange }: CommandPaletteProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const navigate = useNavigate();
  const { openAsset } = useOpenAsset();
  const location = useLocation();
  // Snapshot the project context at palette-open time so a slow
  // search response landing after the user clicks through doesn't
  // start filtering against a different project's id mid-flight.
  const scopedProjectId = useMemo(
    () => activeProjectId(location.pathname),
    [location.pathname],
  );
  const [q, setQ] = useState("");
  const [results, setResults] = useState<AssetSearchHit[]>([]);
  const [loading, setLoading] = useState(false);
  const [nameSearch, setNameSearch] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  // Reset state whenever the palette opens so the user gets a
  // clean slate rather than stale hits from a prior session.
  useEffect(() => {
    if (open) {
      setQ("");
      setResults([]);
      setError(null);
      setCursor(0);
      // Defer focus until after the Dialog's open transition so
      // Radix doesn't yank focus back to its own trap target.
      const timer = setTimeout(() => inputRef.current?.focus(), 10);
      return () => clearTimeout(timer);
    }
    return undefined;
  }, [open]);

  // Debounced fetch. Cancel the in-flight request on every new
  // keystroke so a slow response from an earlier query can't land
  // after a faster response from a later query.
  useEffect(() => {
    const trimmed = q.trim();
    if (!trimmed) {
      setResults([]);
      setError(null);
      setLoading(false);
      return;
    }
    setResults([]);
    setNameSearch(false);
    setLoading(true);
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await searchPaletteAssets(
          trimmed,
          scopedProjectId,
          RESULTS_PAGE_SIZE,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setResults(res.hits);
        setNameSearch(res.nameSearch);
        setCursor(0);
      } catch (err) {
        if (controller.signal.aborted || (err as Error).name === "AbortError") return;
        setError((err as Error).message || defineSourceText("Search failed"));
        setResults([]);
      } finally {
        // Guard against the abort path — otherwise every cancelled
        // in-flight fetch flickers loading off-then-on and the
        // indicator disappears mid-type on fast typers.
        if (!controller.signal.aborted) setLoading(false);
      }
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [q, scopedProjectId]);

  const navigateToHit = useCallback(
    (hit: AssetSearchHit) => {
      // Assets without an accessible project (redacted server-side)
      // have nothing we can route to — drop the click silently.
      if (!hit.project_id) return;
      // Close the palette immediately so it doesn't sit on top of
      // the navigation.
      onOpenChange(false);
      openAsset(hit);
    },
    [openAsset, onOpenChange],
  );

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLInputElement>) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setCursor((c) => Math.min(c + 1, Math.max(0, results.length - 1)));
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        setCursor((c) => Math.max(c - 1, 0));
        return;
      }
      if (event.key === "Enter" && results[cursor]) {
        event.preventDefault();
        navigateToHit(results[cursor]);
      }
    },
    [results, cursor, navigateToHit],
  );

  const emptyState = useMemo(() => {
    if (loading) return i18nT("Searching…");
    if (error) return error;
    if (!q.trim()) return scopedProjectId
      ? i18nT("Search this project’s assets.")
      : i18nT("Search across your projects.");
    return nameSearch ? i18nT("No matching asset names.") : i18nT("No matches.");
  }, [loading, error, q, nameSearch, scopedProjectId, i18nT]);

  const searchAllPath = `/search?q=${encodeURIComponent(q.trim())}`;
  const goTo = (path: string) => {
    navigate(path);
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="sm:max-w-2xl p-0 gap-0 overflow-hidden"
        showCloseButton={false}
      >
        <DialogTitle className="sr-only">{i18nT("Search")}</DialogTitle>
        <DialogDescription className="sr-only">
          {i18nT("Search across every asset in your projects.")}
        </DialogDescription>
        <div className="flex items-center gap-2 border-b border-border px-4 py-3">
          <IconSearch className="h-4 w-4 shrink-0 text-muted-foreground" />
          <Input
            ref={inputRef}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={i18nT("Search assets by name, tag, term…")}
            className="border-0 bg-transparent p-0 shadow-none focus-visible:ring-0 focus-visible:ring-offset-0"
            autoComplete="off"
            aria-label={i18nT("Search assets")}
            role="combobox"
            aria-expanded={results.length > 0}
            aria-controls="cmdk-results-listbox"
            aria-activedescendant={
              results[cursor]
                ? `cmdk-result-${results[cursor].kind}-${results[cursor].id}`
                : undefined
            }
          />
        </div>
        {nameSearch && results.length > 0 && (
          <div role="status" className="border-b border-border px-4 py-1 text-xs text-muted-foreground">
            {i18nT("Asset name matches")}
          </div>
        )}
        <div className="max-h-[420px] overflow-y-auto">
          {results.length === 0 ? (
            <div className="px-4 py-6 text-sm text-muted-foreground">
              {emptyState}
            </div>
          ) : (
            <ul
              id="cmdk-results-listbox"
              role="listbox"
              aria-label={i18nT("Search results")}
            >
              {results.map((hit, idx) => {
                const meta = getSearchAssetKindMeta(hit.kind);
                const selected = idx === cursor;
                return (
                  <li
                    key={`${hit.kind}:${hit.id}`}
                    id={`cmdk-result-${hit.kind}-${hit.id}`}
                    role="option"
                    aria-selected={selected}
                    className={`flex cursor-pointer items-center gap-3 border-b border-border/50 px-4 py-2.5 text-sm last:border-b-0 ${
                      selected ? "bg-accent/60" : "hover:bg-surface-hover"
                    }`}
                    onMouseEnter={() => setCursor(idx)}
                    onClick={() => navigateToHit(hit)}
                  >
                    <span
                      aria-hidden="true"
                      className={`h-2.5 w-2.5 shrink-0 rounded-full ${meta.dotClass}`}
                    />
                    <div className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate font-medium text-foreground">
                        {hit.name || i18nT("(untitled)")}
                      </span>
                      {hit.description && (
                        <span className="truncate text-xs text-muted-foreground">
                          {hit.description}
                        </span>
                      )}
                    </div>
                    {hit.archived_at && (
                      <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-xs text-amber-800">
                        {i18nT("Archived")}
                      </span>
                    )}
                    <span
                      className={`rounded border px-1.5 py-0.5 text-xs ${meta.badgeClass}`}
                    >
                      {i18nT(meta.displayName)}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
        <div className="flex items-center justify-between border-t border-border bg-muted/30 px-4 py-2 text-xs text-muted-foreground">
          {i18nRich("<tag2> <tag0>↑</tag0> <tag1>↓</tag1> to navigate</tag2>", {
            tag0: (chunks) => (
              <kbd className="rounded border border-border px-1">{chunks}</kbd>
            ),
            tag1: (chunks) => (
              <kbd className="rounded border border-border px-1">{chunks}</kbd>
            ),
            tag2: (chunks) => <span>{chunks}</span>,
          })}
          {q.trim() && (
            <span className="flex items-center gap-3">
              <FooterLink
                label={i18nT("See all results →")}
                onClick={() => goTo(scopedProjectId
                  ? `/projects/${scopedProjectId}/workspace?q=${encodeURIComponent(q.trim())}`
                  : searchAllPath)}
              />
              {/* Inside a project the quick search stays in that project, so
                  this is the way from a project to the search page that
                  looks across every project. */}
              {scopedProjectId && (
                <FooterLink
                  label={i18nT("Search all projects →")}
                  onClick={() => goTo(searchAllPath)}
                />
              )}
            </span>
          )}
          {i18nRich(
            "<tag2> <tag0> {value0} </tag0> to open · <tag1> {value1} </tag1> to close</tag2>",
            {
              value0: i18nT("Enter"),
              tag0: (chunks) => (
                <kbd className="rounded border border-border px-1">
                  {chunks}
                </kbd>
              ),
              value1: i18nT("Esc"),
              tag1: (chunks) => (
                <kbd className="rounded border border-border px-1">
                  {chunks}
                </kbd>
              ),
              tag2: (chunks) => <span>{chunks}</span>,
            },
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
