import { IconArrowLeft, IconTrash } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { AssetTagView } from "@/modules/workspace/api";
import { TagChip } from "@/modules/workspace/TagChip";
import {
  TAG_COLOR_SWATCHES,
  deleteProjectTagLabel,
  recolorProjectTag,
  renameProjectTag,
} from "@/modules/workspace/tagBulkApi";

export function InlineTagEditView({
  projectId,
  tag,
  onBack,
  onSaved,
  onDeleted,
}: {
  projectId: string;
  tag: AssetTagView;
  onBack: () => void;
  onSaved: (previousLabel: string, updated: AssetTagView) => void;
  onDeleted: (label: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const [label, setLabel] = useState(tag.label);
  const [color, setColor] = useState<string | null>(tag.color);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const trimmed = label.trim();
  const renamed = trimmed !== tag.label;
  const recolored = color !== tag.color;
  const dirty = Boolean(trimmed) && (renamed || recolored);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!dirty || busy) return;
    setBusy(true);
    try {
      const targetLabel = renamed ? trimmed : tag.label;
      if (renamed) {
        await renameProjectTag(projectId, tag.label, trimmed);
      }
      if (recolored) {
        await recolorProjectTag(projectId, targetLabel, color);
      }
      onSaved(tag.label, { label: targetLabel, color });
    } catch (cause) {
      toast.error(
        cause instanceof Error ? cause.message : i18nT("Could not update tag"),
      );
    } finally {
      setBusy(false);
    }
  };

  const removeEverywhere = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await deleteProjectTagLabel(projectId, tag.label);
      onDeleted(tag.label);
    } catch (cause) {
      toast.error(
        cause instanceof Error ? cause.message : i18nT("Could not delete tag"),
      );
    } finally {
      setBusy(false);
    }
  };

  const pickerValue = color && /^#[0-9a-fA-F]{6}$/.test(color) ? color : "#64748b";

  return (
    <form
      onSubmit={(event) => void save(event)}
      data-testid="inline-tag-edit-view"
      className="flex flex-col gap-2.5"
    >
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={onBack}
          aria-label={i18nT("Back to tags")}
          className="inline-flex items-center gap-1 rounded px-1 py-0.5 text-xs font-medium text-muted-foreground hover:bg-surface-hover hover:text-foreground"
        >
          <IconArrowLeft size={13} />
          {i18nT("Edit tag")}
        </button>
        <TagChip tag={{ label: trimmed || tag.label, color }} compact />
      </div>

      <input
        type="text"
        autoFocus
        maxLength={128}
        value={label}
        onChange={(event) => setLabel(event.target.value)}
        onKeyDown={(event) => {
          event.stopPropagation();
          if (event.key === "Escape") {
            event.preventDefault();
            onBack();
          }
        }}
        aria-label={i18nT("Tag name")}
        data-testid="inline-tag-edit-name"
        className="h-7 w-full rounded-md border border-input bg-background px-2 text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
      />

      <div className="flex flex-col gap-1.5">
        <span className="text-caption font-medium text-muted-foreground">
          {i18nT("Color")}
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          <LightweightTooltip label={i18nT("Default (no color)")}>
            <button
              type="button"
              aria-label={i18nT("Default (no color)")}
              data-testid="inline-tag-color-none"
              onClick={() => setColor(null)}
              className={cn(
                "grid size-4.5 place-items-center rounded-full border border-border bg-muted text-[9px] text-muted-foreground",
                color === null &&
                  "ring-2 ring-foreground/40 ring-offset-1 ring-offset-popover",
              )}
            >
              &times;
            </button>
          </LightweightTooltip>
          {TAG_COLOR_SWATCHES.map((swatch) => (
            <button
              key={swatch}
              type="button"
              aria-label={i18nT("Tag color {value0}", { value0: swatch })}
              data-testid={`inline-tag-edit-color-${swatch}`}
              onClick={() => setColor(swatch)}
              className={cn(
                "size-4.5 rounded-full transition-transform",
                color === swatch &&
                  "scale-110 ring-2 ring-foreground/40 ring-offset-1 ring-offset-popover",
              )}
              style={{ backgroundColor: swatch }}
            />
          ))}
          <LightweightTooltip label={i18nT("Custom color")}>
            <input
              type="color"
              aria-label={i18nT("Custom color")}
              value={pickerValue}
              onChange={(event) => setColor(event.target.value)}
              className="h-5 w-6 cursor-pointer rounded border border-border bg-background p-0.5"
            />
          </LightweightTooltip>
        </div>
      </div>

      <p className="text-caption text-muted-foreground">
        {i18nT("Changes apply to every item with this tag in this project.")}
      </p>

      <div className="flex items-center justify-between gap-2 border-t border-border/60 pt-2">
        {confirmDelete ? (
          <Button
            type="button"
            size="xs"
            variant="destructive"
            disabled={busy}
            data-testid="inline-tag-confirm-delete"
            onClick={() => void removeEverywhere()}
            className="rounded-md"
          >
            {i18nT("Delete everywhere")}
          </Button>
        ) : (
          <Button
            type="button"
            size="xs"
            variant="ghost"
            disabled={busy}
            data-testid="inline-tag-delete"
            onClick={() => setConfirmDelete(true)}
            className="rounded-md text-muted-foreground hover:text-destructive"
          >
            <IconTrash size={12} />
            {i18nT("Delete")}
          </Button>
        )}
        <Button
          type="submit"
          size="xs"
          disabled={!dirty || busy}
          data-testid="inline-tag-save"
          className="rounded-md"
        >
          {busy ? i18nT("Saving…") : i18nT("Save")}
        </Button>
      </div>
    </form>
  );
}
