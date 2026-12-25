import { useSurfaceOpen } from "./surface-activity";
/**
 * MultiSelectPopover — compact dropdown trigger that opens a popover
 * containing a fuzzy-searchable checkbox list. Designed for
 * persistently-visible sidebars (e.g. the network filter panel)
 * where an inline checkbox list would scroll forever.
 *
 * Empty selection is "match all" (the trigger renders ``allLabel``);
 * the parent's filter logic decides what that means.
 */

import { IconSearch, IconX } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { Input } from "@/components/ui/input";
import {
  MultiSelectTriggerButton,
  type MultiSelectOption,
} from "@/components/ui/multi-select-trigger";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export type { MultiSelectOption } from "@/components/ui/multi-select-trigger";

const OPTION_ROW_HEIGHT = 28;
const VISIBLE_OPTION_ROWS = 12;
const OPTION_OVERSCAN = 6;

type FuzzySearch<T> = { search: (query: string) => { item: T }[] };

let fuzzySearchModulePromise: Promise<typeof import("@/lib/fuse")> | null =
  null;
const fuzzyIndexCache = new WeakMap<
  MultiSelectOption[],
  FuzzySearch<MultiSelectOption>
>();

function loadFuzzySearchModule() {
  fuzzySearchModulePromise ??= import("@/lib/fuse");
  return fuzzySearchModulePromise;
}

interface MultiSelectPopoverProps {
  options: MultiSelectOption[];
  selected: string[];
  onChange: (next: string[]) => void;
  allLabel?: string;
  searchPlaceholder?: string;
  emptyMessage?: string;
  triggerClassName?: string;
  ariaLabel?: string;
  initialOpen?: boolean;
  disabled?: boolean;
  onLoadMore?: () => void;
  loadingMore?: boolean;
  moreLabel?: string;
}

export function MultiSelectPopover({
  options,
  selected,
  onChange,
  allLabel = defineSourceText("All"),
  searchPlaceholder,
  emptyMessage = defineSourceText("No values"),
  triggerClassName,
  ariaLabel,
  initialOpen = false,
  disabled = false,
  onLoadMore,
  loadingMore = false,
  moreLabel,
}: MultiSelectPopoverProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [open, setOpen] = useState(() => initialOpen);
  const [search, setSearch] = useState("");
  const [visible, setVisible] = useState(options);
  const [scrollTop, setScrollTop] = useState(0);
  const selectedValues = useMemo(() => new Set(selected), [selected]);

  const labelByValue = useMemo(() => {
    const m = new Map<string, string>();
    for (const o of options) m.set(o.value, o.label ?? o.value);
    return m;
  }, [options]);

  useEffect(() => {
    let cancelled = false;
    const q = search.trim();
    if (!q) {
      void Promise.resolve().then(() => {
        if (!cancelled) setVisible(options);
      });
      return () => {
        cancelled = true;
      };
    }
    const needle = q.toLowerCase();
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setVisible(
        options.filter((option) =>
          `${option.label ?? ""} ${option.value}`
            .toLowerCase()
            .includes(needle),
        ),
      );
    });
    void loadFuzzySearchModule().then(({ createFuzzySearch }) => {
      if (cancelled) return;
      let fuse = fuzzyIndexCache.get(options);
      if (!fuse) {
        fuse = createFuzzySearch(options, ["label", "value"]);
        fuzzyIndexCache.set(options, fuse);
      }
      setVisible(fuse.search(q).map((result) => result.item));
    });
    return () => {
      cancelled = true;
    };
  }, [search, options]);

  const toggle = useCallback(
    (value: string) => {
      if (selectedValues.has(value)) {
        onChange(selected.filter((v) => v !== value));
      } else {
        onChange([...selected, value]);
      }
    },
    [selected, selectedValues, onChange],
  );

  const clearSelection = useCallback(() => onChange([]), [onChange]);
  const orderedOptions = useMemo(() => {
    if (selected.length === 0) return visible;
    const pinned = visible.filter((option) => selectedValues.has(option.value));
    const pinnedValues = new Set(pinned.map((option) => option.value));
    const remaining = visible.filter(
      (option) => !pinnedValues.has(option.value),
    );
    return [...pinned, ...remaining];
  }, [selected, selectedValues, visible]);
  const virtualWindow = useMemo(() => {
    const maxScrollTop = Math.max(
      0,
      (orderedOptions.length - VISIBLE_OPTION_ROWS) * OPTION_ROW_HEIGHT,
    );
    const boundedScrollTop = Math.min(scrollTop, maxScrollTop);
    const start = Math.max(
      0,
      Math.floor(boundedScrollTop / OPTION_ROW_HEIGHT) - OPTION_OVERSCAN,
    );
    const end = Math.min(
      orderedOptions.length,
      start + VISIBLE_OPTION_ROWS + OPTION_OVERSCAN * 2,
    );
    return {
      start,
      end,
      topHeight: start * OPTION_ROW_HEIGHT,
      bottomHeight: Math.max(
        0,
        (orderedOptions.length - end) * OPTION_ROW_HEIGHT,
      ),
      options: orderedOptions.slice(start, end),
    };
  }, [orderedOptions, scrollTop]);

  const activityProps = useSurfaceOpen({ open: open && !disabled, onOpenChange: setOpen });
  return (
    <PopoverPrimitive.Root {...activityProps}>
      <PopoverPrimitive.Trigger asChild>
        <MultiSelectTriggerButton
          selected={selected}
          labelByValue={labelByValue}
          allLabel={allLabel}
          ariaLabel={ariaLabel}
          disabled={disabled}
          className={triggerClassName}
        />
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align="start"
          sideOffset={4}
          collisionPadding={8}
          className="z-50 flex max-h-[var(--radix-popover-content-available-height)] flex-col w-(--radix-popover-trigger-width) max-w-[var(--radix-popover-content-available-width)] rounded-xl border border-border/60 bg-popover p-2 text-popover-foreground shadow-lg data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0"
        >
          {options.length === 0 ? (
            <p className="px-2 py-3 text-center text-[11px] text-muted-foreground">
              {emptyMessage}
            </p>
          ) : (
            <div className="flex min-h-0 flex-col gap-1.5">
              <div className="relative shrink-0">
                <IconSearch
                  size={12}
                  className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground"
                />
                <Input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder={
                    searchPlaceholder ??
                    i18nT("Search {value0}…", { value0: options.length })
                  }
                  className="h-7 pl-7 text-xs"
                  aria-label={i18nT("Search")}
                  autoFocus
                />
                {search && (
                  <button
                    type="button"
                    onClick={() => setSearch("")}
                    className="absolute right-1 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground"
                    aria-label={i18nT("Clear search")}
                  >
                    <IconX size={12} />
                  </button>
                )}
              </div>
              <ul
                role="listbox"
                aria-multiselectable="true"
                className="min-h-0 overflow-y-scroll pr-1"
                style={{
                  height:
                    Math.min(orderedOptions.length, VISIBLE_OPTION_ROWS) *
                    OPTION_ROW_HEIGHT,
                  maxHeight: VISIBLE_OPTION_ROWS * OPTION_ROW_HEIGHT,
                }}
                onScroll={(event) =>
                  setScrollTop(event.currentTarget.scrollTop)
                }
              >
                {visible.length === 0 ? (
                  <li className="px-2 py-3 text-center text-[11px] text-muted-foreground">
                    {i18nT("No matches")}
                  </li>
                ) : (
                  <>
                    {virtualWindow.topHeight > 0 && (
                      <li
                        aria-hidden
                        style={{ height: virtualWindow.topHeight }}
                      />
                    )}
                    {virtualWindow.options.map((opt) => {
                      const checked = selectedValues.has(opt.value);
                      const label = opt.label ?? opt.value;
                      return (
                        <li
                          key={opt.value}
                          style={{ height: OPTION_ROW_HEIGHT }}
                        >
                          <label className="flex h-full cursor-pointer items-center gap-2 rounded-lg px-1.5 text-xs hover:bg-surface-hover">
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggle(opt.value)}
                              className="h-3 w-3"
                            />
                            {opt.color !== undefined && (
                              <span
                                className="inline-block h-2 w-2 shrink-0 rounded-full"
                                style={{ backgroundColor: opt.color }}
                              />
                            )}
                            <span className="flex-1 truncate" title={label}>
                              {label || i18nT("(empty)")}
                            </span>
                            {opt.count !== undefined && (
                              <span className="shrink-0 text-[10px] text-muted-foreground">
                                {opt.count.toLocaleString(getActiveLocale())}
                              </span>
                            )}
                          </label>
                        </li>
                      );
                    })}
                    {virtualWindow.bottomHeight > 0 && (
                      <li
                        aria-hidden
                        style={{ height: virtualWindow.bottomHeight }}
                      />
                    )}
                  </>
                )}
              </ul>
              {onLoadMore && (
                <button type="button" className="shrink-0 border-t py-1 text-xs text-muted-foreground hover:text-foreground"
                  disabled={loadingMore} onClick={onLoadMore}>
                  {loadingMore ? i18nT("Loading…") : moreLabel ?? i18nT("Load more")}
                </button>
              )}
              <div className="flex shrink-0 items-center justify-between border-t pt-1.5 text-[10px] text-muted-foreground">
                <span>
                  {i18nRich("{value0} of {value1} selected {value2}", {
                    value0: selected.length,
                    value1: options.length,
                    value2:
                      visible.length > virtualWindow.options.length
                        ? i18nT(" · showing {start}-{end}", {
                            start: virtualWindow.start + 1,
                            end: virtualWindow.end,
                          })
                        : "",
                  })}
                </span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() =>
                      onChange([
                        ...new Set([
                          ...selected,
                          ...options.map((option) => option.value),
                        ]),
                      ])
                    }
                    disabled={options.every((option) =>
                      selectedValues.has(option.value),
                    )}
                    className="rounded-full px-1.5 hover:bg-surface-hover hover:text-foreground disabled:opacity-50"
                  >
                    {i18nT("Select all")}
                  </button>
                  {selected.length > 0 && (
                    <button
                      type="button"
                      onClick={clearSelection}
                      className="rounded-full px-1.5 hover:bg-surface-hover hover:text-foreground"
                    >
                      {i18nT("Clear")}
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}
