import { IconPlus } from "@tabler/icons-react";
import { useEffect, useId, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { TagChip } from "./TagChip";
import { type AssetTagView, fetchProjectTagLabels } from "./api";
import { useI18n } from "@/lib/i18n";

interface TagEditorProps {
  projectId: string;
  existingLabels: string[];
  onAdd: (label: string, color?: string) => Promise<void> | void;
  /** Dense styling to match ``TagChip compact``. */
  compact?: boolean;
  /** Open the input immediately when the editor first mounts. */
  autoOpen?: boolean;
}

/** Small inline control that pops an input for entering a new tag
 * label, with autocomplete from the project's existing tag vocabulary.
 *
 * Kept self-contained: lazily loads the label catalog when
 * the input opens so rows that never edit tags pay zero network cost.
 */
export function TagEditor({
  projectId,
  existingLabels,
  onAdd,
  compact,
  autoOpen = false,
}: TagEditorProps) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(autoOpen);
  const [value, setValue] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [allLabels, setAllLabels] = useState<AssetTagView[]>([]);
  const [color, setColor] = useState<string>();
  const listboxId = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);

  // Refresh on open so recently added and recolored tags are available.
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    fetchProjectTagLabels(projectId)
      .then((labels) => {
        if (!cancelled) setAllLabels(labels);
      })
      .catch(() => {
        if (!cancelled) setAllLabels([]);
      });
    return () => {
      cancelled = true;
    };
  }, [open, projectId]);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  const matchingTag = allLabels.find((tag) => tag.label === value.trim());
  const suggestions = allLabels.filter(({ label }) => {
    if (!value.trim()) return false;
    if (existingLabels.includes(label)) return false;
    return label.toLowerCase().includes(value.toLowerCase());
  });

  const commit = async (label: string, selectedColor?: string) => {
    const trimmed = label.trim();
    if (!trimmed || submitting) return;
    if (existingLabels.includes(trimmed)) {
      setValue("");
      return;
    }
    setSubmitting(true);
    try {
      await onAdd(trimmed, selectedColor);
      setValue("");
      setOpen(false);
    } finally {
      setSubmitting(false);
    }
  };

  if (!open) {
    return (
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setColor(undefined);
          setOpen(true);
        }}
        data-testid="tag-editor-open"
        className={cn(
          "text-muted-foreground hover:text-foreground inline-flex items-center gap-1 rounded-full border border-dashed font-medium transition-colors",
          compact ? "px-1.5 py-0.5 text-caption" : "px-2 py-0.5 text-xs",
        )}
      >
        <IconPlus className={compact ? "h-2.5 w-2.5" : "h-3 w-3"} />
        {i18nT("Tag")}
      </button>
    );
  }

  const swatchColor = color ?? matchingTag?.color ?? "#64748b";
  const pickerColor =
    swatchColor.length === 4
      ? "#" + [...swatchColor.slice(1)].map((digit) => digit + digit).join("")
      : swatchColor.slice(0, 7);
  const hasSuggestions = suggestions.length > 0;

  return (
    <span
      className="relative inline-flex items-center gap-1"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onClick={(e) => e.stopPropagation()}
      data-testid="tag-editor-open-input"
    >
      <input
        ref={inputRef}
        type="text"
        role="combobox"
        aria-expanded={hasSuggestions}
        aria-controls={listboxId}
        aria-autocomplete="list"
        aria-label={i18nT("Add tag")}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            void commit(value, color);
          } else if (e.key === "Escape") {
            setValue("");
            setOpen(false);
          }
        }}
        placeholder={i18nT("Tag name")}
        disabled={submitting}
        data-testid="tag-editor-input"
        className={cn(
          "bg-background border-border focus-visible:outline-primary/70 rounded-full border focus-visible:outline focus-visible:outline-2",
          compact
            ? "w-24 px-2 py-0.5 text-caption"
            : "w-28 px-2.5 py-0.5 text-xs",
        )}
      />
      <LightweightTooltip label={i18nT("Color")}>
        <input
          type="color"
          aria-label={i18nT("Color")}
          disabled={submitting}
          value={pickerColor}
          onChange={(event) => {
            setColor(event.target.value);
            inputRef.current?.focus();
          }}
          className="h-6 w-7 cursor-pointer rounded border bg-background p-0.5"
        />
      </LightweightTooltip>
      {hasSuggestions && (
        <ul
          id={listboxId}
          role="listbox"
          className="bg-popover border-border absolute left-0 top-full z-10 mt-1 min-w-[140px] overflow-hidden rounded-md border shadow-md"
          data-testid="tag-editor-suggestions"
        >
          {suggestions.slice(0, 6).map((tag) => (
            <li key={tag.label} role="option" aria-selected={false}>
              <button
                type="button"
                onMouseDown={(e) => {
                  e.preventDefault();
                }}
                onClick={(e) => {
                  e.stopPropagation();
                  void commit(tag.label);
                }}
                className="hover:bg-surface-hover block w-full truncate px-2 py-1 text-left text-xs"
                data-testid={`tag-editor-suggestion-${tag.label}`}
              >
                <TagChip tag={tag} compact />
              </button>
            </li>
          ))}
        </ul>
      )}
    </span>
  );
}
