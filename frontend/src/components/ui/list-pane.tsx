import type { ReactNode } from "react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { SearchField } from "./search-field";

/** Left list of a list/detail page: label, filter, items, and a create slot. */
export function ListPane({
  label,
  query,
  onQuery,
  action,
  children,
  footer,
}: {
  label: string;
  query?: string;
  onQuery?: (value: string) => void;
  action?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  return (
    <aside
      aria-label={label}
      className="flex w-64 shrink-0 flex-col border-r bg-surface-sunken"
    >
      <div className="flex items-center justify-between gap-2 px-3 pb-2 pt-3">
        <span className="text-label font-medium text-muted-foreground">
          {label}
        </span>
        {action}
      </div>
      {onQuery && (
        <div className="px-3 pb-2">
          <SearchField
            density="compact"
            label={i18nT("Filter {label}", { label })}
            placeholder={i18nT("Filter")}
            value={query ?? ""}
            onValueChange={onQuery}
          />
        </div>
      )}
      <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2">
        {children}
      </div>
      {footer && <div className="border-t p-3">{footer}</div>}
    </aside>
  );
}

/** One item in a `ListPane`. The current item takes the active fill. */
export function ListPaneItem({
  selected,
  onSelect,
  title,
  meta,
}: {
  selected: boolean;
  onSelect: () => void;
  title: ReactNode;
  meta?: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-current={selected ? "true" : undefined}
      onClick={onSelect}
      className={cn(
        "flex h-8 w-full items-center gap-2 rounded-full px-3 text-left text-meta transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        selected
          ? "bg-surface-active font-medium text-primary"
          : "text-foreground/85 hover:bg-surface-hover",
      )}
    >
      <span className="min-w-0 flex-1 truncate">{title}</span>
      {meta !== undefined && (
        <span className="shrink-0 text-caption tabular-nums text-muted-foreground">
          {meta}
        </span>
      )}
    </button>
  );
}
