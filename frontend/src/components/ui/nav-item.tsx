import type {
  ElementType,
  HTMLAttributes,
  MouseEvent,
  ReactNode,
  Ref,
} from "react";
import { NavLink } from "react-router-dom";
import { cn } from "@/lib/utils";
import { useDensity, type Density } from "./density-context";

const HEIGHT: Record<Density, string> = {
  compact: "h-7 gap-2 px-2.5 text-label",
  comfortable: "h-8 gap-3 px-3 text-body",
};

const GLYPH: Record<Density, string> = {
  compact: "size-3.5",
  comfortable: "size-4",
};

function navItemClass(active: boolean, collapsed: boolean, density: Density) {
  return cn(
    "flex w-full min-w-0 items-center rounded-full text-left transition-colors duration-150",
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
    HEIGHT[density],
    // Nav rails sit on their own tinted background, so hover darkens it
    // translucently instead of using the page's solid hover fill.
    active
      ? "bg-surface-active font-medium text-primary"
      : "text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground",
    collapsed && "justify-center px-0",
  );
}

/**
 * Other DOM props pass through to the link or button, so a NavItem can be a
 * Radix `asChild` trigger (for example the tooltip on a collapsed rail).
 */
export interface NavItemProps extends Omit<
  HTMLAttributes<HTMLElement>,
  "children" | "className" | "onClick" | "aria-label"
> {
  icon?: ElementType<{ className?: string }>;
  label: ReactNode;
  /**
   * Accessible name. Defaults to a plain-text `label` while collapsed, when
   * the label is not shown.
   */
  ariaLabel?: string;
  /** A route. Active state follows the route unless `active` is given. */
  to?: string;
  /** Match the route exactly, as React Router's `end`. */
  end?: boolean;
  onClick?: (event: MouseEvent<HTMLElement>) => void;
  active?: boolean;
  /** Icon only, for a collapsed rail. Wrap it in a tooltip. */
  collapsed?: boolean;
  /** Count or badge at the end of the row. */
  trailing?: ReactNode;
  density?: Density;
  className?: string;
  ref?: Ref<HTMLAnchorElement & HTMLButtonElement>;
}

/** One row of a navigation rail: icon, label, and the active pill. */
export function NavItem({
  icon: Icon,
  label,
  ariaLabel,
  to,
  end,
  onClick,
  active,
  collapsed = false,
  trailing,
  density,
  className,
  ref,
  ...dom
}: NavItemProps) {
  const resolved = useDensity(density);
  const name =
    ariaLabel ?? (collapsed && typeof label === "string" ? label : undefined);
  const body = (
    <>
      {Icon && <Icon className={cn("shrink-0", GLYPH[resolved])} />}
      {!collapsed && <span className="min-w-0 flex-1 truncate">{label}</span>}
      {!collapsed && trailing}
    </>
  );
  if (to !== undefined)
    return (
      <NavLink
        {...dom}
        ref={ref}
        to={to}
        end={end}
        aria-label={name}
        onClick={onClick}
        className={({ isActive }) =>
          cn(navItemClass(active ?? isActive, collapsed, resolved), className)
        }
      >
        {body}
      </NavLink>
    );
  return (
    <button
      {...dom}
      ref={ref}
      type="button"
      aria-label={name}
      aria-current={active ? "page" : undefined}
      onClick={onClick}
      className={cn(
        navItemClass(active ?? false, collapsed, resolved),
        className,
      )}
    >
      {body}
    </button>
  );
}
