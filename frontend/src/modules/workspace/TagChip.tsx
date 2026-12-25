import { ShellXIcon } from "@/components/layout/ShellIcons";
import { cn } from "@/lib/utils";
import type { AssetTagView } from "./api";
import { useI18n } from "@/lib/i18n";

const HEX_COLOR = /^#[0-9a-fA-F]{3,8}$/;

interface TagChipProps {
  tag: AssetTagView;
  onRemove?: () => void;
  /** When true, the chip is sized smaller for dense contexts (rows). */
  compact?: boolean;
}

/** The tag's color, or null when it has none or it is not a hex color.
 * Colors are validated as hex on write; re-check before building a style
 * from one so a row written outside the API can never inject CSS. */
function tagColor(tag: AssetTagView): string | null {
  return tag.color && HEX_COLOR.test(tag.color) ? tag.color : null;
}

/** A tag as a small colored dot, for rows too narrow for its label. The
 * label is its tooltip; uncolored tags use the muted foreground. */
export function TagDot({ tag }: { tag: AssetTagView }) {
  const color = tagColor(tag);
  return (
    <span
      className={cn(
        "inline-block h-2 w-2 shrink-0 rounded-full",
        !color && "bg-muted-foreground/60",
      )}
      style={color ? { backgroundColor: color } : undefined}
      title={tag.label}
      data-testid="tag-dot"
      data-label={tag.label}
    />
  );
}

/** A single tag rendered as a colored pill.
 *
 * When ``color`` is a hex string (validated backend-side to match
 * ``^#[0-9a-fA-F]{3,8}$``), the chip renders with that tint; otherwise
 * it falls back to the neutral muted palette. An optional ``onRemove``
 * callback exposes a small × button so the same component works for
 * both read-only displays and inline editing.
 */
export function TagChip({ tag, onRemove, compact }: TagChipProps) {
  const { t: i18nT } = useI18n();
  const color = tagColor(tag);
  const tint = color
    ? {
        backgroundColor: `${color}1a`, // ~10% alpha
        borderColor: `${color}40`, // ~25% alpha
        color,
      }
    : undefined;
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border font-medium",
        compact ? "px-1.5 py-0.5 text-caption" : "px-2 py-0.5 text-xs",
        !color && "bg-muted/40 text-muted-foreground border-border",
      )}
      style={tint}
      title={tag.label}
      data-testid="tag-chip"
      data-label={tag.label}
    >
      {tag.label}
      {onRemove && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onRemove();
          }}
          aria-label={i18nT("Remove tag {value0}", { value0: tag.label })}
          className={cn(
            "rounded-full opacity-70 transition-opacity hover:opacity-100",
          )}
          data-testid={`tag-chip-remove-${tag.label}`}
        >
          <ShellXIcon className={compact ? "h-2.5 w-2.5" : "h-3 w-3"} />
        </button>
      )}
    </span>
  );
}
