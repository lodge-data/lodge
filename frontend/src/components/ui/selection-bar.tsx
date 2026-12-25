import type { ReactNode } from "react";
import { IconX } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";
import { IconAction } from "./icon-action";

/**
 * The bar that replaces a list's filters while anything is selected: clear,
 * count, then bulk actions (usually `IconAction size="row"` and an overflow
 * menu).
 */
export function SelectionBar({
  count,
  onClear,
  children,
}: {
  count: number;
  onClear: () => void;
  children: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  return (
    // Actions sit on the muted bar, so they read darker than row actions.
    <div className="flex h-10 min-w-0 flex-1 items-center gap-1 rounded-full bg-muted px-1.5 [&_button]:text-foreground/80">
      <IconAction label={i18nT("Clear selection")} size="row" onClick={onClear}>
        <IconX size={18} />
      </IconAction>
      <span className="mr-2 shrink-0 text-body font-medium">
        {i18nT("{count} selected", { count })}
      </span>
      {children}
    </div>
  );
}

/**
 * Polite live region for a list's status ("3 selected", "Loading"). Keep one
 * per list so every action is announced in one place.
 */
export function ListStatus({
  children,
  ...data
}: { children: ReactNode } & { [key: `data-${string}`]: string | undefined }) {
  return (
    <span
      {...data}
      tabIndex={-1}
      role="status"
      aria-live="polite"
      className="sr-only"
    >
      {children}
    </span>
  );
}
