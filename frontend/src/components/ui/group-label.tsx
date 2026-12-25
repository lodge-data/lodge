import type { ReactNode } from "react";
import { IconChevronDown, IconChevronRight } from "@tabler/icons-react";
import { cn } from "@/lib/utils";

const LABEL =
  "flex w-full items-center gap-1.5 px-3 pb-1 pt-1 text-label font-medium text-muted-foreground";

/**
 * The sentence-case label over a group of rows in a rail or on a page. It
 * replaces the uppercase tracked labels. Pass `expanded` and `onToggle` to
 * make the group collapsible.
 */
export function GroupLabel({
  children,
  expanded,
  onToggle,
  className,
}: {
  children: ReactNode;
  expanded?: boolean;
  onToggle?: () => void;
  className?: string;
}) {
  if (!onToggle) return <div className={cn(LABEL, className)}>{children}</div>;
  const Chevron = expanded ? IconChevronDown : IconChevronRight;
  return (
    <button
      type="button"
      aria-expanded={expanded}
      onClick={onToggle}
      className={cn(
        LABEL,
        "rounded-full text-left hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        className,
      )}
    >
      <Chevron className="size-3 shrink-0" aria-hidden />
      <span className="min-w-0 truncate">{children}</span>
    </button>
  );
}
