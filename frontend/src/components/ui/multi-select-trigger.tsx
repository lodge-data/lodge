import * as React from "react";
import { ShellChevronDownIcon } from "@/components/layout/ShellIcons";
import { cn } from "@/lib/utils";

export interface MultiSelectOption {
  value: string;
  label?: string;
  count?: number;
  color?: string;
}

interface MultiSelectTriggerButtonProps extends Omit<
  React.ComponentPropsWithoutRef<"button">,
  "children"
> {
  selected: string[];
  labelByValue: Map<string, string>;
  allLabel: string;
  ariaLabel?: string;
}

export const MultiSelectTriggerButton = React.forwardRef<
  HTMLButtonElement,
  MultiSelectTriggerButtonProps
>(function MultiSelectTriggerButton(
  { selected, labelByValue, allLabel, ariaLabel, className, ...props },
  ref,
) {
  const triggerSummary = formatMultiSelectSummary(
    selected,
    labelByValue,
    allLabel,
  );
  return (
    <button
      ref={ref}
      type="button"
      aria-label={ariaLabel}
      className={cn(
        "inline-flex h-7 w-full shrink-0 items-center justify-start gap-1 whitespace-nowrap rounded-lg border bg-background px-2 text-xs font-normal transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50",
        className,
      )}
      {...props}
    >
      <span
        className={cn(
          "flex-1 truncate text-left",
          selected.length === 0 && "text-muted-foreground",
        )}
        title={triggerSummary}
      >
        {triggerSummary}
      </span>
      {selected.length > 0 && (
        <span className="rounded-full bg-surface-active px-1.5 text-caption text-primary">
          {selected.length}
        </span>
      )}
      <ShellChevronDownIcon
        size={12}
        className="shrink-0 text-muted-foreground"
      />
    </button>
  );
});

function formatMultiSelectSummary(
  selected: string[],
  labelByValue: Map<string, string>,
  allLabel: string,
): string {
  if (selected.length === 0) return allLabel;
  if (selected.length === 1) {
    return labelByValue.get(selected[0]) ?? selected[0];
  }
  const names = selected
    .slice(0, 2)
    .map((value) => labelByValue.get(value) ?? value)
    .join(", ");
  if (selected.length <= 2) return names;
  return `${names} +${selected.length - 2}`;
}
