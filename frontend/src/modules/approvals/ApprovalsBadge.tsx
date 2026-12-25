import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

/** Small count pill shown on the Approvals sub-nav tab. Renders nothing
 * when ``count`` is 0 (or negative, defensively) so a caught-up queue leaves
 * the tab clean. Caps the display at ``99+`` like the notification badge.
 *
 * Kept as a pure, prop-driven component (the polling lives in
 * :func:`usePendingApprovalCount`) so it renders deterministically for the
 * unit test and can sit inline inside the tab's ``NavLink``. */
export function ApprovalsBadge({
  count,
  className,
}: {
  count: number;
  /** Override placement (default: inline with a small left margin). The
   * Automation Builder overlays it on its toolbar button instead. */
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  if (count <= 0) return null;
  return (
    <span
      data-testid="approvals-pending-badge"
      aria-label={i18nT("{value0} pending", { value0: count })}
      className={cn(
        "inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-primary px-1 text-caption font-semibold leading-none text-primary-foreground",
        className ?? "ml-1.5",
      )}
    >
      {count > 99 ? "99+" : count}
    </span>
  );
}
