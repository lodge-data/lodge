import { useNodeCardIntent } from "./nodeCardIntent";
import { IconRoute, IconSearch, IconX } from "@tabler/icons-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Input } from "@/components/ui/input";
import type { SearchResult } from "./types";
import { useI18n } from "@/lib/i18n";

interface GraphSearchOverlayProps {
  /** Live results for the current query, owned by ``useNetworkData``. */
  results: SearchResult[];
  /** Debounced query dispatcher (calls the hook's ``searchEntities``). */
  onSearch: (query: string) => void;
  /** Find mode: select + focus the picked entity. */
  onPick: (id: string) => void;
  /** Non-null switches the overlay to "pick a path target" mode. */
  pathSource: { id: string; label: string } | null;
  /** Path mode: find the shortest path from ``pathSource`` to the pick. */
  onPickPathTarget: (id: string) => void;
  /** Leave path mode without picking a target. */
  onCancelPath: () => void;
  /** Rendered in the pane header rather than floating over the canvas: the
   *  field sits in the row and its results drop down over the canvas. */
  inline?: boolean;
}

const SEARCH_DEBOUNCE_MS = 35;

/**
 * Compact entity search pinned to the top-left of the ontology canvas.
 *
 * One control serves two jobs: free entity search (click a result to select +
 * focus it) and shortest-path target picking (when ``pathSource`` is set, the
 * picked result becomes the path destination). Keeping both in one overlay
 * means the user never loses their place: starting a path from the detail
 * panel drops focus straight here with the source already pinned.
 */
export function GraphSearchOverlay({
  results,
  onSearch,
  onPick,
  pathSource,
  onPickPathTarget,
  onCancelPath,
  inline = false,
}: GraphSearchOverlayProps) {
  const { t: i18nT } = useI18n();
  const cardIntent = useNodeCardIntent();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const debounceRef = useRef<number | null>(null);
  const listboxId = useId();
  const pathMode = pathSource !== null;

  // Debounce search dispatch so each keystroke doesn't hit the API.
  const dispatchSearch = useCallback(
    (value: string) => {
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
      debounceRef.current = window.setTimeout(() => {
        onSearch(value);
      }, SEARCH_DEBOUNCE_MS);
    },
    [onSearch],
  );

  useEffect(() => {
    return () => {
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
    };
  }, []);

  // Focus the field when this instance is the path-target picker. The parent
  // remounts the overlay (keyed on find/path mode) when path mode toggles, so
  // transient query/dropdown state resets declaratively and ``pathMode`` is
  // constant for this instance — this effect only performs the DOM focus, no
  // setState. The stale dropdown stays closed (``open`` starts false) until
  // the user types, so old results never leak into the picker.
  useEffect(() => {
    if (pathMode) inputRef.current?.focus();
  }, [pathMode]);

  const handleChange = (value: string) => {
    setQuery(value);
    setActiveIndex(-1);
    setOpen(value.trim().length > 0);
    dispatchSearch(value);
  };

  const reset = useCallback(() => {
    setQuery("");
    setOpen(false);
    setActiveIndex(-1);
    onSearch("");
  }, [onSearch]);

  const pick = useCallback(
    (id: string) => {
      if (pathMode) {
        onPickPathTarget(id);
      } else {
        onPick(id);
      }
      reset();
    },
    [pathMode, onPick, onPickPathTarget, reset],
  );

  const visible = open && results.length > 0;
  useEffect(() => {
    const result = visible && !pathMode ? results[activeIndex] : undefined;
    cardIntent(result?.id ?? null, result?.entity_type);
    return () => cardIntent(null);
  }, [activeIndex, cardIntent, pathMode, results, visible]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Escape") {
      // Stop the canvas-level Escape handler from also clearing the
      // graph selection underneath the search box.
      event.stopPropagation();
      if (query) {
        reset();
      } else if (pathMode) {
        onCancelPath();
      } else {
        inputRef.current?.blur();
      }
      return;
    }
    if (!visible) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((i) => Math.min(i + 1, results.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((i) => Math.max(i - 1, 0));
    } else if (event.key === "Enter") {
      event.preventDefault();
      const choice = results[activeIndex] ?? results[0];
      if (choice) pick(choice.id);
    }
  };

  return (
    <div
      className={
        inline
          ? "relative z-20 w-56 max-w-full"
          : "absolute left-2 top-2 z-20 w-64 max-w-[calc(100%-1rem)] rounded-md bg-[#09090b] p-0.5 shadow-[0_0_0_1px_rgba(255,255,255,0.08)]"
      }
      data-testid="graph-search"
    >
      <div className="relative">
        <IconSearch
          size={13}
          className={
            inline
              ? "pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground"
              : "pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-zinc-400"
          }
        />
        <Input
          ref={inputRef}
          value={query}
          onChange={(e) => handleChange(e.target.value)}
          onFocus={() => setOpen(query.trim().length > 0)}
          onKeyDown={handleKeyDown}
          placeholder={
            pathMode ? i18nT("Search path target…") : i18nT("Search nodes…")
          }
          aria-label={
            pathMode ? i18nT("Search path target") : i18nT("Search nodes")
          }
          aria-expanded={visible}
          aria-controls={visible ? listboxId : undefined}
          className={
            inline
              ? "h-7 pl-7 pr-7 text-xs"
              : "h-8 border-white/15 bg-zinc-900/95 pl-7 pr-7 text-xs text-zinc-100 shadow-sm placeholder:text-zinc-400 focus-visible:ring-cyan-400/45"
          }
        />
        {(query || pathMode) && (
          <button
            type="button"
            onClick={() => (pathMode ? onCancelPath() : reset())}
            className={
              inline
                ? "absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
                : "absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-zinc-400 hover:bg-white/10 hover:text-zinc-100"
            }
            aria-label={pathMode ? i18nT("Cancel path") : i18nT("Clear search")}
          >
            <IconX size={13} />
          </button>
        )}
      </div>

      <div className={inline ? "absolute left-0 right-0 top-full" : undefined}>
      {pathMode && (
        <div className="mt-1 flex items-center gap-1 rounded border border-amber-400/55 bg-zinc-950/95 px-2 py-1 text-caption text-amber-200 shadow-sm">
          <IconRoute size={12} className="shrink-0" />
          <span className="truncate">
            {i18nT("Path from")}
            <span className="font-medium">{pathSource.label}</span>
          </span>
        </div>
      )}

      {visible && (
        <ul
          id={listboxId}
          role="listbox"
          aria-label={i18nT("Entity search results")}
          className="mt-1 max-h-64 overflow-y-auto rounded border border-white/10 bg-zinc-950 text-zinc-100 shadow-md"
        >
          {results.map((result, index) => (
            <li key={result.id}>
              <button
                type="button"
                role="option"
                aria-selected={index === activeIndex}
                onMouseEnter={() => setActiveIndex(index)}
                onFocus={() => setActiveIndex(index)}
                onClick={() => pick(result.id)}
                className={`flex w-full items-center gap-2 px-2 py-1 text-left text-xs hover:bg-white/10 ${
                  index === activeIndex ? "bg-white/10" : ""
                }`}
              >
                <span className="flex-1 truncate" title={result.canonical_name}>
                  {result.canonical_name}
                </span>
                <span className="shrink-0 text-caption capitalize text-zinc-400">
                  {result.entity_type}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      </div>
    </div>
  );
}
