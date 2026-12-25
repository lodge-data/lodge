import type { ReactNode } from "react";
import { IconCheck, IconChevronDown, IconX } from "@tabler/icons-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { useDensity, type Density } from "./density-context";
import { Tooltip, TooltipContent, TooltipTrigger } from "./tooltip";

const CHIP_HEIGHT = { compact: "h-6", comfortable: "h-8" } as const;

/**
 * A filter chip: at rest it names the filter and opens its options; once a
 * value is chosen it shows the value in the active fill with a clear button.
 * Children are the dropdown items.
 */
export function FilterChip({
  label,
  value,
  onClear,
  children,
  density,
}: {
  label: string;
  /** The chosen value's display text, or null when the filter is off. */
  value: string | null;
  onClear: () => void;
  children: ReactNode;
  density?: Density;
}) {
  const { t: i18nT } = useI18n();
  const resolved = useDensity(density);
  const active = value !== null;
  return (
    <span
      className={cn(
        "flex min-w-0 max-w-full shrink-0 items-center rounded-lg border text-meta transition-colors duration-150",
        CHIP_HEIGHT[resolved],
        active
          ? "selection-glass text-foreground"
          : "hover:bg-surface-hover",
      )}
    >
      <DropdownMenu>
        <Tooltip>
          <TooltipTrigger asChild>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="flex h-full min-w-0 flex-1 items-center gap-1.5 overflow-hidden whitespace-nowrap rounded-lg pl-3 pr-2 font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {active && <IconCheck size={14} className="shrink-0" />}
                <span className="min-w-0 truncate">{value ?? label}</span>
                {!active && <IconChevronDown size={14} className="shrink-0" />}
              </button>
            </DropdownMenuTrigger>
          </TooltipTrigger>
          <TooltipContent>{value ?? label}</TooltipContent>
        </Tooltip>
        <DropdownMenuContent align="start" className="max-h-80 w-56">
          {children}
        </DropdownMenuContent>
      </DropdownMenu>
      {active && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              aria-label={i18nT("Clear {label} filter", { label })}
              className="mr-1 grid size-6 shrink-0 place-items-center rounded-full hover:bg-selection-fill focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onClick={onClear}
            >
              <IconX size={14} />
            </button>
          </TooltipTrigger>
          <TooltipContent>
            {i18nT("Clear {label} filter", { label })}
          </TooltipContent>
        </Tooltip>
      )}
    </span>
  );
}

/** A chip that toggles one value on or off (`aria-pressed`). */
export function ToggleChip({
  pressed,
  onToggle,
  disabled,
  children,
  density,
}: {
  pressed: boolean;
  onToggle: () => void;
  disabled?: boolean;
  children: ReactNode;
  density?: Density;
}) {
  const resolved = useDensity(density);
  return (
    <button
      type="button"
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onToggle}
      className={cn(
        "inline-flex items-center gap-1 rounded-lg border px-2.5 text-label transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50",
        resolved === "compact" ? "h-6" : "h-7",
        pressed
          ? "selection-glass font-medium text-foreground"
          : "border-input bg-background text-foreground/80 hover:bg-surface-hover",
      )}
    >
      {pressed && <IconCheck size={12} stroke={2.5} className="-ml-0.5" />}
      {children}
    </button>
  );
}

/** Toggle chips for picking several items from a short list. */
export function ChipGroup({
  label,
  items,
  selected,
  onToggle,
  disabled,
  className,
}: {
  label: string;
  items: { id: string; name: string }[];
  selected: string[];
  onToggle: (id: string, on: boolean) => void;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className={cn("flex flex-wrap gap-1.5", className)}
    >
      {items.map((item) => {
        const on = selected.includes(item.id);
        return (
          <ToggleChip
            key={item.id}
            pressed={on}
            disabled={disabled}
            onToggle={() => onToggle(item.id, !on)}
          >
            {item.name}
          </ToggleChip>
        );
      })}
    </div>
  );
}
