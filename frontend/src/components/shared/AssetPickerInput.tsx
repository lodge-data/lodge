import { IconLoader2, IconSearch, IconX } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import type { AssetKind } from "@/modules/workspace/api";
import { ASSET_KIND_META } from "@/modules/workspace/assetKindMeta";
import { cn, FOCUS_WITHIN_RING } from "@/lib/utils";
import { buildAssetPickerSearchPath } from "./assetPickerSearch";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface AssetPickerValue {
  id: string;
  kind: AssetKind;
  name: string;
}

function isKnownAssetKind(k: string): k is AssetKind {
  return k in ASSET_KIND_META;
}

interface AssetSearchHit {
  id: string;
  kind: string;
  name: string;
  description: string;
  project_id: string | null;
}

interface AssetSearchResponse {
  total: number;
  hits: AssetSearchHit[];
}

interface Props {
  value: AssetPickerValue | null;
  onChange: (value: AssetPickerValue | null) => void;
  /** Constrain results to a single kind. Omit to search all kinds. */
  kindFilter?: AssetKind;
  /** Constrain results to a single project. Omit for global accessible search. */
  projectIdFilter?: string;
  searchPathBuilder?: (opts: {
    query: string;
    size?: number;
    kindFilter?: AssetKind;
    projectIdFilter?: string;
  }) => string;
  placeholder?: string;
  disabled?: boolean;
  testId?: string;
}

const DEBOUNCE_MS = 200;
/** Searchable picker that returns a valid {id, kind, name} tuple.
 *
 * Backs onto `GET /api/search/assets`, which requires the OpenSearch
 * index to be populated — in environments where it isn't, the
 * dropdown shows the backend error and the caller can still submit
 * nothing (the parent form should disable submit when value is null).
 * Kept deliberately small: no facet filters, no pagination, no
 * keyboard nav beyond Escape; extend here if a future form needs
 * more. */
export function AssetPickerInput({
  value,
  onChange,
  kindFilter,
  projectIdFilter,
  searchPathBuilder = buildAssetPickerSearchPath,
  placeholder = defineSourceText("Search assets by name…"),
  disabled = false,
  testId,
}: Props) {
  const { t: i18nT } = useI18n();
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<AssetSearchHit[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (!trimmed && !kindFilter) return;
    let cancelled = false;
    const handle = setTimeout(() => {
      if (cancelled) return;
      setLoading(true);
      apiFetch<AssetSearchResponse>(
        searchPathBuilder({
          query: trimmed,
          kindFilter,
          projectIdFilter,
        }),
      )
        .then((data) => {
          if (cancelled) return;
          // Drop hits whose kind the frontend doesn't know about — keeps
          // the render safe and makes the selection path's type guard
          // unreachable in the normal case.
          setHits(data.hits.filter((h) => isKnownAssetKind(h.kind)));
          setError(null);
        })
        .catch((err) => {
          if (cancelled) return;
          setError(err instanceof Error ? err.message : defineSourceText("Search failed"));
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, DEBOUNCE_MS);
    return () => {
      cancelled = true;
      clearTimeout(handle);
    };
  }, [query, kindFilter, projectIdFilter, open, searchPathBuilder]);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [open]);

  const selectHit = (h: AssetSearchHit) => {
    if (!isKnownAssetKind(h.kind)) {
      setError(defineSourceText("Unknown asset kind \"{value0}\" — frontend is out of date", { value0: h.kind }));
      return;
    }
    onChange({ id: h.id, kind: h.kind, name: h.name });
    setQuery("");
    setOpen(false);
  };

  const clear = () => {
    onChange(null);
    setQuery("");
    setOpen(false);
  };

  if (value) {
    const meta = ASSET_KIND_META[value.kind];
    const Icon = meta?.Icon;
    return (
      <div
        className="border-border bg-background flex items-center gap-2 rounded border px-2 py-1 text-xs"
        data-testid={testId}
      >
        {Icon && <Icon className="text-muted-foreground h-3.5 w-3.5" />}
        <span className="text-foreground flex-1 truncate font-medium">
          {value.name}
        </span>
        <span
          className={`rounded border px-1 py-0.5 text-[9px] uppercase tracking-wide ${
            meta?.badgeClass ?? ""
          }`}
        >
          {i18nT(meta?.displayName ?? value.kind)}
        </span>
        <button
          type="button"
          onClick={clear}
          disabled={disabled}
          className="text-muted-foreground hover:text-foreground rounded p-0.5 disabled:opacity-50"
          aria-label={i18nT("Clear selection")}
        >
          <IconX className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  return (
    <div ref={containerRef} className="relative" data-testid={testId}>
      <div
        className={cn(
          "border-border bg-background flex items-center gap-1.5 rounded border px-2 py-1 text-xs",
          FOCUS_WITHIN_RING,
        )}
      >
        <IconSearch className="text-muted-foreground h-3.5 w-3.5" />
        <input
          type="text"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setOpen(false);
          }}
          placeholder={placeholder}
          disabled={disabled}
          className="flex-1 bg-transparent outline-none disabled:opacity-50"
        />
        {loading && (
          <IconLoader2 className="text-muted-foreground h-3.5 w-3.5 animate-spin" />
        )}
      </div>
      {open && (query.trim() || kindFilter) && (
        <div className="border-border bg-popover absolute z-20 mt-1 max-h-72 w-full overflow-y-auto rounded border shadow-lg">
          {error ? (
            <div className="text-destructive px-3 py-2 text-xs">{error}</div>
          ) : hits.length === 0 ? (
            <div className="text-muted-foreground px-3 py-2 text-xs">
              {loading ? i18nT("Searching…") : i18nT("No matches")}
            </div>
          ) : (
            <ul>
              {hits.map((h) => {
                const meta = isKnownAssetKind(h.kind)
                  ? ASSET_KIND_META[h.kind]
                  : undefined;
                const Icon = meta?.Icon;
                return (
                  <li key={`${h.kind}:${h.id}`}>
                    <button
                      type="button"
                      onClick={() => selectHit(h)}
                      className="hover:bg-surface-hover flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs"
                    >
                      {Icon && (
                        <Icon className="text-muted-foreground h-3.5 w-3.5 shrink-0" />
                      )}
                      <span className="text-foreground flex-1 truncate">
                        {h.name}
                      </span>
                      <span
                        className={`shrink-0 rounded border px-1 py-0.5 text-[9px] uppercase tracking-wide ${
                          meta?.badgeClass ?? ""
                        }`}
                      >
                        {i18nT(meta?.displayName ?? h.kind)}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
