import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Row container for a list pane beside a detail column. */
export function Pane({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn("flex min-h-0 min-w-0 flex-1 overflow-hidden", className)}
    >
      {children}
    </div>
  );
}

/** Scrolling content column with a readable max width. */
export function Detail({
  children,
  wide = false,
}: {
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <div className="min-w-0 flex-1 overflow-y-auto">
      <div
        className={cn(
          "mx-auto flex w-full min-w-0 flex-col gap-5 px-6 py-5",
          wide ? "max-w-6xl" : "max-w-4xl",
        )}
      >
        {children}
      </div>
    </div>
  );
}

const TITLE = {
  1: "text-title font-normal",
  2: "text-heading font-medium",
} as const;

/**
 * Title, metadata, description and actions for a page or a detail column.
 * Use level 1 for the page itself and level 2 inside a detail column.
 */
export function PageHeader({
  title,
  description,
  meta,
  actions,
  level = 2,
}: {
  title: ReactNode;
  description?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  level?: 1 | 2;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        {level === 1 ? (
          <h1 className={TITLE[1]}>{title}</h1>
        ) : (
          <h2 className={TITLE[2]}>{title}</h2>
        )}
        {meta && (
          <div className="mt-1 flex flex-wrap items-center gap-1.5">{meta}</div>
        )}
        {description && (
          <p className="mt-1.5 max-w-2xl text-meta text-muted-foreground">
            {description}
          </p>
        )}
      </div>
      {actions && (
        <div className="flex shrink-0 items-center gap-1.5">{actions}</div>
      )}
    </div>
  );
}
