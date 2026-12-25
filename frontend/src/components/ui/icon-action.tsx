import type { ComponentProps, ReactNode, Ref } from "react";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { cn } from "@/lib/utils";
import { useDensity, type Density } from "./density-context";

export type IconActionSize = Density | "row";

const BASE =
  "grid shrink-0 place-items-center rounded-full transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring aria-pressed:bg-surface-active aria-pressed:text-primary data-[state=open]:bg-foreground/10 disabled:pointer-events-none disabled:opacity-40";

const TONES = {
  neutral: "text-muted-foreground hover:bg-foreground/10 hover:text-foreground",
  danger:
    "text-muted-foreground hover:bg-destructive/10 hover:text-destructive",
} as const;

const SIZES: Record<IconActionSize, string> = {
  /** Toolbars in workspaces. */
  compact: "size-7",
  /** Inside rows and selection bars. */
  row: "size-8",
  /** Toolbars on full pages. */
  comfortable: "size-9",
};

type ButtonProps = Omit<
  ComponentProps<"button">,
  "children" | "aria-label" | "title"
>;

export interface IconActionProps extends ButtonProps {
  /** Accessible name, also the tooltip unless `tooltip` is given. */
  label: string;
  tooltip?: ReactNode;
  children: ReactNode;
  /** Shows the pressed state and sets `aria-pressed`. */
  pressed?: boolean;
  /** Defaults to the surrounding density, or `row` for a row action. */
  size?: IconActionSize;
  tone?: keyof typeof TONES;
  /**
   * A per-row action in a list that is one tab stop: it stays out of the tab
   * order and keeps pointer and double-click events from reaching the row.
   */
  rowAction?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

/**
 * Round icon-only button with a real tooltip. It forwards every other prop to
 * its button, so it can be a Radix `asChild` trigger.
 */
export function IconAction({
  label,
  tooltip,
  children,
  pressed,
  size,
  tone = "neutral",
  rowAction = false,
  className,
  onClick,
  onPointerDown,
  onDoubleClick,
  ...props
}: IconActionProps) {
  const density = useDensity();
  const resolved = size ?? (rowAction ? "row" : density);
  const button = (
    <button
      type="button"
      {...props}
      aria-label={label}
      aria-pressed={pressed}
      tabIndex={rowAction ? -1 : props.tabIndex}
      className={cn(BASE, TONES[tone], SIZES[resolved], className)}
      onPointerDown={(event) => {
        if (rowAction) event.stopPropagation();
        onPointerDown?.(event);
      }}
      onDoubleClick={(event) => {
        if (rowAction) event.stopPropagation();
        onDoubleClick?.(event);
      }}
      onClick={(event) => {
        if (rowAction) event.stopPropagation();
        onClick?.(event);
      }}
    >
      {children}
    </button>
  );
  return (
    <LightweightTooltip label={tooltip ?? label}>
      {props.disabled ? <span className="inline-flex">{button}</span> : button}
    </LightweightTooltip>
  );
}
