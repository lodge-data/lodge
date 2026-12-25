import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { defineSourceText as i18nT } from "@/lib/i18n";

const stepClass =
  "rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-40";

/** Compact "1-25 of 312" footer with previous and next icon buttons. */
export function PageControls({
  offset,
  total,
  size = 25,
  onChange,
}: {
  offset: number;
  total: number;
  size?: number;
  onChange: (offset: number) => void;
}) {
  if (total <= size && offset === 0) return null;
  return (
    <div className="flex shrink-0 items-center justify-end gap-1 border-t px-3 py-1.5 text-caption text-muted-foreground">
      <span className="tabular-nums">
        {total
          ? i18nT("{from}-{to} of {total}", {
              from: offset + 1,
              to: Math.min(offset + size, total),
              total,
            })
          : "0"}
      </span>
      <button
        type="button"
        aria-label={i18nT("Previous")}
        className={stepClass}
        disabled={!offset}
        onClick={() => onChange(Math.max(0, offset - size))}
      >
        <IconChevronLeft size={14} />
      </button>
      <button
        type="button"
        aria-label={i18nT("Next")}
        className={stepClass}
        disabled={offset + size >= total}
        onClick={() => onChange(offset + size)}
      >
        <IconChevronRight size={14} />
      </button>
    </div>
  );
}
