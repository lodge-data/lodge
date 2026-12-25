import type { ReactNode } from "react";
import { IconPlus } from "@tabler/icons-react";
import { cn } from "@/lib/utils";

/**
 * A bounded group on a settings or detail page: header with title,
 * description and actions over padded content, or edge to edge for tables
 * and lists (`flush`).
 */
export function Section({
  title,
  description,
  actions,
  children,
  flush = false,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  flush?: boolean;
}) {
  return (
    <section className="min-w-0 rounded-xl border bg-background">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-border/60 px-4 py-3">
        <div className="min-w-0">
          <h3 className="text-body font-medium">{title}</h3>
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
      <div className={flush ? "min-w-0 overflow-x-auto" : "min-w-0 p-4"}>
        {children}
      </div>
    </section>
  );
}

/** Inline error message for a section or form. Renders nothing when empty. */
export function ErrorNote({
  children,
  action,
}: {
  children: ReactNode;
  /** A recovery control at the end of the note, such as Retry. */
  action?: ReactNode;
}) {
  if (!children) return null;
  return (
    <div
      role="alert"
      className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-label text-destructive"
    >
      <span className="min-w-0 flex-1 break-words">{children}</span>
      {action}
    </div>
  );
}

/** Small text button for "add another" inside a form, never a full-width bar. */
export function AddButton({
  children,
  onClick,
  disabled,
}: {
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "inline-flex h-7 w-fit items-center gap-1 rounded-full px-2.5 text-label font-medium text-primary",
        "hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
      )}
    >
      <IconPlus size={13} stroke={2.25} />
      {children}
    </button>
  );
}
