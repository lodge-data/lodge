import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

/** The strip that says whose eyes the page is seen through. */
export function ViewAsBar({
  label,
  withheld = 0,
  onEnd,
  ending,
  error,
  floating = false,
  children,
}: {
  label: string;
  /** Marked records left out because the administrator is not cleared for them. */
  withheld?: number;
  onEnd: () => void;
  ending: boolean;
  error: string;
  /** Float over the page instead of taking a row of it, for full-height layouts. */
  floating?: boolean;
  children?: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="view-as-banner"
      className={`flex flex-wrap items-center justify-center gap-x-3 gap-y-1 bg-sky-600 px-3 py-1.5 text-xs text-white shadow-sm ${
        floating
          ? "fixed bottom-3 left-1/2 z-[60] w-max max-w-[calc(100vw-2rem)] -translate-x-1/2 rounded-lg shadow-lg"
          : "shrink-0 border-b border-sky-600/30"
      }`}
    >
      <span className="min-w-0 break-words font-medium">
        {i18nT("Viewing as {label}, read only", { label })}
      </span>
      {withheld > 0 ? (
        <span className="min-w-0 break-words">
          {i18nT(
            "{count, plural, one {# marked record is left out because you are not cleared for it.} other {# marked records are left out because you are not cleared for them.}}",
            { count: withheld },
          )}
        </span>
      ) : null}
      {children}
      <Button size="xs" variant="secondary" onClick={onEnd} disabled={ending}>
        {ending ? i18nT("Ending") : i18nT("End")}
      </Button>
      {error ? <span className="basis-full text-center">{error}</span> : null}
    </div>
  );
}
