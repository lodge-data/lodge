import type { ReactNode } from "react";
import type { TablerIcon } from "@tabler/icons-react";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

/** A relative time with the full date and time on hover. */
export function RunTime({
  value,
  className,
}: {
  value: string | null;
  className?: string;
}) {
  const { formatRelativeTime, formatDateTime } = useI18n();
  if (!value) return null;
  return (
    <time
      dateTime={value}
      title={formatDateTime(value)}
      className={cn(
        "whitespace-nowrap text-caption text-muted-foreground",
        className,
      )}
    >
      {formatRelativeTime(value)}
    </time>
  );
}

/**
 * One row in the run health lists: an icon, the name, a status pill and a
 * time on the first line, then a plain reason, optional details and actions.
 */
export function RunHealthRow({
  icon: Icon,
  title,
  status,
  time,
  meta,
  children,
  actions,
  tone = "default",
}: {
  icon: TablerIcon;
  title: ReactNode;
  status?: ReactNode;
  time?: ReactNode;
  meta?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  tone?: "default" | "danger";
}) {
  return (
    <li className="flex gap-3 border-t border-border/60 px-4 py-3 first:border-t-0">
      <span
        aria-hidden
        className={cn(
          "mt-px grid size-7 shrink-0 place-items-center rounded-full",
          tone === "danger"
            ? "bg-destructive/10 text-destructive"
            : "bg-muted text-muted-foreground",
        )}
      >
        <Icon size={15} />
      </span>
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="min-w-0 break-words text-meta font-medium">
            {title}
          </span>
          {status}
          {time && <span className="ml-auto">{time}</span>}
        </div>
        {meta && (
          <p className="break-words text-label text-muted-foreground">{meta}</p>
        )}
        {children}
        {actions && (
          <div className="flex flex-wrap items-center gap-1.5 pt-1">
            {actions}
          </div>
        )}
      </div>
    </li>
  );
}

/** A titled, bordered list of run health rows with a count and actions. */
export function RunHealthSection({
  title,
  count,
  description,
  actions,
  children,
  labelledBy,
}: {
  title: ReactNode;
  count?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  labelledBy: string;
}) {
  return (
    <section
      aria-labelledby={labelledBy}
      className="min-w-0 rounded-xl border bg-background"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-4 py-2.5">
        <div className="min-w-0">
          <h3
            id={labelledBy}
            className="flex items-center gap-2 text-meta font-medium"
          >
            {title}
            {count}
          </h3>
          {description && (
            <p className="mt-0.5 text-label text-muted-foreground">
              {description}
            </p>
          )}
        </div>
        {actions && (
          <div className="flex shrink-0 items-center gap-1.5">{actions}</div>
        )}
      </header>
      {children}
    </section>
  );
}
