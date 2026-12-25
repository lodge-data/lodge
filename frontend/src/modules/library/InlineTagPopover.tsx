import {
  IconCheck,
  IconMinus,
  IconPencil,
  IconPlus,
  IconTag,
} from "@tabler/icons-react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { IconAction } from "@/components/ui/icon-action";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useSurfaceOpen } from "@/components/ui/surface-activity";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import {
  createAssetTag,
  deleteAssetTagByLabel,
  fetchProjectTagLabels,
  type AssetKind,
  type AssetTagView,
} from "@/modules/workspace/api";
import { TagChip, TagDot } from "@/modules/workspace/TagChip";
import type { LibraryItem } from "./api";
import { TAG_COLOR_SWATCHES } from "@/modules/workspace/tagBulkApi";
import { InlineTagEditView } from "./InlineTagEditView";

export interface InlineTagTarget {
  kind: AssetKind;
  id: string;
  tags: AssetTagView[];
}

/**
 * Compact anchored popover for toggling, adding, or removing tags directly
 * from a Library row's Tags cell or the multi-select SelectionBar.
 */
export function InlineTagPopover({
  projectId,
  targets,
  onChanged,
  trigger,
  align = "start",
}: {
  projectId: string;
  targets: InlineTagTarget[];
  onChanged: () => void;
  trigger: ReactNode;
  align?: "start" | "center" | "end";
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [newColor, setNewColor] = useState<string>(TAG_COLOR_SWATCHES[0]);
  const [catalog, setCatalog] = useState<AssetTagView[]>([]);
  const [busyLabel, setBusyLabel] = useState<string | null>(null);
  const [editingTag, setEditingTag] = useState<AssetTagView | null>(null);
  const [localMap, setLocalMap] = useState<Record<string, AssetTagView[]>>({});
  const inputRef = useRef<HTMLInputElement>(null);
  const surfaceProps = useSurfaceOpen({
    open,
    onOpenChange: (next) => {
      setOpen(next);
      if (next) {
        setQuery("");
        setEditingTag(null);
        setLocalMap(
          Object.fromEntries(targets.map((target) => [target.id, target.tags])),
        );
      }
    },
  });

  useEffect(() => {
    if (!open) return;
    let active = true;
    void fetchProjectTagLabels(projectId)
      .then((labels) => {
        if (active) setCatalog(labels);
      })
      .catch(() => {
        if (active) setCatalog([]);
      });
    return () => {
      active = false;
    };
  }, [open, projectId]);

  const currentTagsFor = (target: InlineTagTarget): AssetTagView[] =>
    localMap[target.id] ?? target.tags;

  const tagCounts = useMemo(() => {
    const counts = new Map<string, { tag: AssetTagView; count: number }>();
    for (const target of targets) {
      for (const tag of currentTagsFor(target)) {
        const entry = counts.get(tag.label);
        if (entry) entry.count += 1;
        else counts.set(tag.label, { tag, count: 1 });
      }
    }
    return counts;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targets, localMap]);

  const allTags = useMemo(() => {
    const map = new Map<string, AssetTagView>();
    for (const tag of catalog) map.set(tag.label, tag);
    for (const { tag } of tagCounts.values()) {
      if (!map.has(tag.label)) map.set(tag.label, tag);
    }
    return Array.from(map.values()).sort((a, b) =>
      a.label.localeCompare(b.label),
    );
  }, [catalog, tagCounts]);

  const trimmed = query.trim();
  const lowered = trimmed.toLowerCase();
  const filtered = allTags.filter((tag) =>
    !lowered ? true : tag.label.toLowerCase().includes(lowered),
  );
  const exactMatch = allTags.find((tag) => tag.label.toLowerCase() === lowered);
  const appliedTags = Array.from(tagCounts.values()).map((entry) => entry.tag);

  const applyTag = async (label: string, color?: string) => {
    const clean = label.trim();
    if (!clean || busyLabel) return;
    const count = tagCounts.get(clean)?.count ?? 0;
    const remove = count === targets.length;
    setBusyLabel(clean);
    try {
      if (remove) {
        await Promise.all(
          targets.map((target) =>
            deleteAssetTagByLabel(projectId, target.kind, target.id, clean),
          ),
        );
        setLocalMap((prev) => {
          const next = { ...prev };
          for (const target of targets) {
            next[target.id] = (next[target.id] ?? target.tags).filter(
              (tag) => tag.label !== clean,
            );
          }
          return next;
        });
      } else {
        const missing = targets.filter(
          (target) =>
            !currentTagsFor(target).some((tag) => tag.label === clean),
        );
        const created = await Promise.all(
          missing.map((target) =>
            createAssetTag(projectId, {
              asset_kind: target.kind,
              asset_id: target.id,
              label: clean,
              ...(color ? { color } : {}),
            }),
          ),
        );
        const createdTag: AssetTagView = created[0] ?? {
          label: clean,
          color: color ?? null,
        };
        setLocalMap((prev) => {
          const next = { ...prev };
          for (const target of missing) {
            next[target.id] = [
              ...(next[target.id] ?? target.tags),
              createdTag,
            ];
          }
          return next;
        });
        setCatalog((prev) =>
          prev.some((tag) => tag.label === createdTag.label)
            ? prev
            : [...prev, createdTag],
        );
      }
      setQuery("");
      onChanged();
    } catch (cause) {
      toast.error(
        cause instanceof Error ? cause.message : i18nT("Could not update tag"),
      );
    } finally {
      setBusyLabel(null);
      inputRef.current?.focus();
    }
  };

  const stop = (event: { stopPropagation: () => void }) =>
    event.stopPropagation();

  return (
    <PopoverPrimitive.Root {...surfaceProps}>
      <PopoverPrimitive.Trigger asChild>{trigger}</PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align={align}
          sideOffset={4}
          onClick={stop}
          onDoubleClick={stop}
          onPointerDown={stop}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            inputRef.current?.focus();
          }}
          data-testid="inline-tag-popover"
          className="z-50 w-64 rounded-lg border border-border bg-popover p-2 text-popover-foreground shadow-md outline-none"
        >
          {editingTag ? (
            <InlineTagEditView
              projectId={projectId}
              tag={editingTag}
              onBack={() => setEditingTag(null)}
              onSaved={(previousLabel, updated) => {
                setCatalog((prev) => {
                  const withoutOld = prev.filter(
                    (item) =>
                      item.label !== previousLabel &&
                      item.label !== updated.label,
                  );
                  return [...withoutOld, updated];
                });
                setLocalMap((prev) => {
                  const next = { ...prev };
                  for (const target of targets) {
                    const list = next[target.id] ?? target.tags;
                    const hadOld = list.some((t) => t.label === previousLabel);
                    const filteredList = list.filter(
                      (t) =>
                        t.label !== previousLabel && t.label !== updated.label,
                    );
                    next[target.id] = hadOld
                      ? [...filteredList, updated]
                      : list.map((t) =>
                          t.label === updated.label ? updated : t,
                        );
                  }
                  return next;
                });
                setEditingTag(null);
                onChanged();
              }}
              onDeleted={(deletedLabel) => {
                setCatalog((prev) =>
                  prev.filter((item) => item.label !== deletedLabel),
                );
                setLocalMap((prev) => {
                  const next = { ...prev };
                  for (const target of targets) {
                    next[target.id] = (next[target.id] ?? target.tags).filter(
                      (t) => t.label !== deletedLabel,
                    );
                  }
                  return next;
                });
                setEditingTag(null);
                onChanged();
              }}
            />
          ) : (
            <>
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              event.stopPropagation();
              if (event.key === "Enter" && trimmed) {
                event.preventDefault();
                if (exactMatch) void applyTag(exactMatch.label);
                else void applyTag(trimmed, newColor);
              } else if (event.key === "Escape") {
                setOpen(false);
              }
            }}
            placeholder={i18nT("Filter or create tag…")}
            aria-label={i18nT("Filter or create tag")}
            data-testid="inline-tag-input"
            className="h-7 w-full rounded-md border border-input bg-background px-2 text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
          />

          {appliedTags.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1 border-b border-border/60 pb-2">
              {appliedTags.map((tag) => (
                <TagChip
                  key={tag.label}
                  tag={tag}
                  compact
                  onRemove={() => void applyTag(tag.label)}
                />
              ))}
            </div>
          )}

          <div className="mt-1.5 max-h-44 overflow-y-auto">
            {filtered.map((tag) => {
              const count = tagCounts.get(tag.label)?.count ?? 0;
              const allOn = count === targets.length;
              const someOn = count > 0 && count < targets.length;
              return (
                <div
                  key={tag.label}
                  className="group/tagrow flex items-center gap-0.5 rounded-md transition-colors hover:bg-surface-hover"
                >
                  <button
                    type="button"
                    disabled={busyLabel !== null}
                    onClick={() => void applyTag(tag.label)}
                    data-testid={`inline-tag-option-${tag.label}`}
                    className={cn(
                      "flex min-w-0 flex-1 items-center gap-2 px-2 py-1 text-left text-xs disabled:opacity-50",
                      allOn && "font-medium text-foreground",
                    )}
                  >
                    <span
                      className={cn(
                        "grid size-3.5 shrink-0 place-items-center rounded border",
                        allOn || someOn
                          ? "border-foreground bg-foreground text-background"
                          : "border-border bg-background",
                      )}
                    >
                      {allOn ? (
                        <IconCheck size={10} stroke={3} />
                      ) : someOn ? (
                        <IconMinus size={10} stroke={3} />
                      ) : null}
                    </span>
                    <TagDot tag={tag} />
                    <span className="min-w-0 flex-1 truncate">{tag.label}</span>
                  </button>
                  <LightweightTooltip label={i18nT("Edit tag")}>
                    <button
                      type="button"
                      aria-label={i18nT("Edit tag {value0}", {
                        value0: tag.label,
                      })}
                      data-testid={`inline-tag-edit-btn-${tag.label}`}
                      onClick={(event) => {
                        event.stopPropagation();
                        setEditingTag(tag);
                      }}
                      className="mr-1 grid size-5 shrink-0 place-items-center rounded text-muted-foreground opacity-0 transition-opacity hover:bg-selection-fill hover:text-foreground focus-visible:opacity-100 group-hover/tagrow:opacity-100"
                    >
                      <IconPencil size={12} />
                    </button>
                  </LightweightTooltip>
                </div>
              );
            })}

            {filtered.length === 0 && !trimmed && (
              <p className="px-2 py-2 text-caption text-muted-foreground">
                {i18nT("Type a name to create your first tag.")}
              </p>
            )}
          </div>

          {trimmed && !exactMatch && (
            <div className="mt-1.5 border-t border-border/60 pt-1.5">
              <div className="mb-1.5 flex items-center gap-1.5 px-1">
                {TAG_COLOR_SWATCHES.map((swatch) => (
                  <button
                    key={swatch}
                    type="button"
                    aria-label={i18nT("Tag color {value0}", { value0: swatch })}
                    onClick={() => setNewColor(swatch)}
                    className={cn(
                      "size-4 rounded-full transition-transform",
                      newColor === swatch &&
                        "scale-110 ring-2 ring-foreground/40 ring-offset-1 ring-offset-popover",
                    )}
                    style={{ backgroundColor: swatch }}
                  />
                ))}
              </div>
              <button
                type="button"
                disabled={busyLabel !== null}
                onClick={() => void applyTag(trimmed, newColor)}
                data-testid="inline-tag-create"
                className="flex w-full items-center gap-1.5 rounded-md px-2 py-1 text-left text-xs font-medium text-foreground hover:bg-surface-hover disabled:opacity-50"
              >
                <IconPlus size={13} />
                <span className="truncate">
                  {i18nT('Create "{value0}"', { value0: trimmed })}
                </span>
              </button>
            </div>
          )}
            </>
          )}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}

/** Selection-bar action for bulk-tagging one or more selected Library assets. */
export function SelectionTagAction({
  projectId,
  selection,
  onChanged,
}: {
  projectId: string;
  selection: LibraryItem[];
  onChanged: () => void;
}) {
  const { t: i18nT } = useI18n();
  const targets = selection
    .filter(
      (
        item,
      ): item is LibraryItem & { asset: NonNullable<LibraryItem["asset"]> } =>
        Boolean(item.asset),
    )
    .map((item) => ({
      kind: item.asset.kind,
      id: item.asset.id,
      tags: item.asset.tags,
    }));
  if (targets.length === 0) return null;
  return (
    <InlineTagPopover
      projectId={projectId}
      targets={targets}
      onChanged={onChanged}
      trigger={
        <IconAction size="row" label={i18nT("Tags")}>
          <IconTag size={18} />
        </IconAction>
      }
    />
  );
}
