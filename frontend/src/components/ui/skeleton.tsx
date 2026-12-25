import { cn } from "@/lib/utils";

/**
 * A single pulsing placeholder block.
 *
 * Skeletons in Lodge stand in for the *shape* of the content that is coming,
 * not for a generic "busy" state -- the point is that the layout does not jump
 * when the real data lands. Callers size the block with `className`.
 *
 * The pulse is purely decorative: the surrounding skeleton owns the
 * `role="status"` / accessible label, so individual blocks stay `aria-hidden`
 * and screen readers hear one announcement instead of a dozen.
 */
export function Skeleton({ className }: { className?: string }) {
  return (
    <div
      aria-hidden
      className={cn("animate-pulse rounded-sm bg-muted", className)}
    />
  );
}
