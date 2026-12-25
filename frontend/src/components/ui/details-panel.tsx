import type { ReactNode } from "react";
import { IconX } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { IconAction } from "./icon-action";

/**
 * A details side panel beside a list: raised rounded surface, header with
 * the item's mark, title and close button, and a scrolling body.
 */
export function DetailsPanel({
  label,
  mark,
  title,
  onClose,
  children,
  className,
  ...data
}: {
  /** Accessible name of the panel, such as "Details". */
  label: string;
  mark?: ReactNode;
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  className?: string;
} & { [key: `data-${string}`]: string | undefined }) {
  const { t: i18nT } = useI18n();
  return (
    <aside
      {...data}
      aria-label={label}
      className={cn(
        "my-2 mr-3 flex w-80 min-w-0 shrink-0 flex-col overflow-hidden rounded-2xl bg-surface-raised @max-[800px]:w-64",
        className,
      )}
    >
      <div className="flex shrink-0 items-center gap-3 px-4 pb-2 pt-4">
        {mark}
        <h2 className="min-w-0 flex-1 truncate text-heading font-medium">
          {title}
        </h2>
        <IconAction label={i18nT("Close details")} size="row" onClick={onClose}>
          <IconX size={18} />
        </IconAction>
      </div>
      <div className="min-h-0 flex-1 space-y-5 overflow-auto px-4 pb-4">
        {children}
      </div>
    </aside>
  );
}

/** A titled group inside a details panel. */
export function DetailsSection({
  title,
  children,
  className,
}: {
  title: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("space-y-2", className)}>
      <h3 className="text-body font-medium">{title}</h3>
      {children}
    </section>
  );
}

/** Label and value list. */
export function Facts({ children }: { children: ReactNode }) {
  return <dl className="space-y-3">{children}</dl>;
}

export function Fact({
  label,
  children,
}: {
  label: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="space-y-0.5">
      <dt className="text-label font-medium text-muted-foreground">{label}</dt>
      <dd className="break-words text-body">{children}</dd>
    </div>
  );
}

const PILL_BUTTON = {
  primary: "bg-primary text-primary-foreground hover:bg-primary/90",
  secondary: "border bg-background hover:bg-surface-hover",
} as const;

/** Rounded text button used in details panels and empty states. */
export function PillButton({
  tone = "secondary",
  onClick,
  children,
}: {
  tone?: keyof typeof PILL_BUTTON;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className={cn(
        "inline-flex h-9 items-center gap-1.5 rounded-full px-4 text-body font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        PILL_BUTTON[tone],
      )}
      onClick={onClick}
    >
      {children}
    </button>
  );
}
