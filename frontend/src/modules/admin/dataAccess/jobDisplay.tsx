import { defineSourceText as i18nT } from "@/lib/i18n";
import { IconChevronRight } from "@tabler/icons-react";
import type { ReactNode } from "react";
import { isInFlight, statusLabel, statusTone } from "./jobStatus";
import { Pill } from "@/components/ui/pill";

// Shared status vocabulary for access work (jobs, reviews, approvals).

export function StatusPill({
  status,
  labels,
}: {
  status: string;
  labels?: Partial<Record<string, string>>;
}) {
  return <Pill tone={statusTone(status)}>{statusLabel(status, labels)}</Pill>;
}

/** Thin progress bar. Without a total it pulses while work is in flight. */
export function ProgressBar({
  processed,
  total,
  status,
}: {
  processed: number;
  total?: number | null;
  status: string;
}) {
  const inFlight = isInFlight(status);
  const known = typeof total === "number" && total > 0;
  if (!known && !inFlight) return null;
  const percent = known
    ? Math.min(100, Math.round((processed / (total as number)) * 100))
    : 40;
  return (
    <div
      role="progressbar"
      aria-label={i18nT("Progress")}
      aria-valuemin={0}
      aria-valuemax={known ? (total as number) : undefined}
      aria-valuenow={known ? processed : undefined}
      className="h-1 w-full overflow-hidden rounded-full bg-muted"
    >
      <div
        className={`h-full rounded-full ${
          status === "failed" ? "bg-destructive" : "bg-primary"
        } ${known ? "" : "animate-pulse"}`}
        style={{ width: `${percent}%` }}
      />
    </div>
  );
}

/** Centered muted line for a section with nothing in it. */
export function EmptyLine({ children }: { children: string }) {
  return (
    <p className="px-4 py-8 text-center text-xs text-muted-foreground">
      {children}
    </p>
  );
}

/** Previous / next row with a range readout, shared by paged lists. */
export function PagerRow({
  offset,
  total,
  size,
  onChange,
  previousLabel,
  nextLabel,
}: {
  offset: number;
  total: number;
  size: number;
  onChange: (offset: number) => void;
  previousLabel: string;
  nextLabel: string;
}) {
  if (total <= size) return null;
  const button =
    "h-7 rounded-lg px-2 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-40 disabled:hover:bg-transparent";
  return (
    <div className="flex items-center justify-end gap-2 border-t px-4 py-2 text-xs text-muted-foreground">
      <button
        type="button"
        className={button}
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - size))}
      >
        {previousLabel}
      </button>
      <span className="tabular-nums">
        {i18nT("{from} to {to} of {total}", {
          from: offset + 1,
          to: Math.min(total, offset + size),
          total,
        })}
      </span>
      <button
        type="button"
        className={button}
        disabled={offset + size >= total}
        onClick={() => onChange(offset + size)}
      >
        {nextLabel}
      </button>
    </div>
  );
}

/**
 * A Section that starts collapsed and reports when it opens, so its data loads
 * only when an admin asks for it. Same look as Section.
 */
export function CollapsibleSection({
  title,
  description,
  actions,
  onToggle,
  className,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  onToggle: (open: boolean) => void;
  className?: string;
  children: ReactNode;
}) {
  return (
    <details
      className={`group/panel min-w-0 rounded-lg border bg-card ${className ?? ""}`}
      onToggle={(event) => onToggle(event.currentTarget.open)}
    >
      <summary className="flex cursor-pointer list-none items-start justify-between gap-3 rounded-lg px-4 py-3 select-none hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 [&::-webkit-details-marker]:hidden">
        <span className="flex min-w-0 items-start gap-2">
          <IconChevronRight
            size={14}
            className="mt-0.5 shrink-0 text-muted-foreground transition-transform group-open/panel:rotate-90"
          />
          <span className="min-w-0">
            <span className="block text-sm leading-5 font-semibold">
              {title}
            </span>
            {description && (
              <span className="mt-0.5 block text-xs leading-4 text-muted-foreground">
                {description}
              </span>
            )}
          </span>
        </span>
        {actions && (
          <span className="flex shrink-0 items-center gap-1.5">{actions}</span>
        )}
      </summary>
      <div className="min-w-0 overflow-x-auto border-t">{children}</div>
    </details>
  );
}
