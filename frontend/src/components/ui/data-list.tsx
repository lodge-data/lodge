import type { HTMLAttributes, ReactNode, Ref } from "react";
import { IconArrowDown, IconArrowUp } from "@tabler/icons-react";
import { cn } from "@/lib/utils";
import { ROW_HEIGHT, useDensity, type Density } from "./density-context";

export type SortDirection = "asc" | "desc";

/**
 * Fill and focus classes for one list row. A click selects quietly: the ring
 * belongs to keyboard focus, shown only while the list itself has
 * `focus-visible` (the list container carries `group/grid`).
 */
function rowStateClass({
  selected,
  focused = false,
}: {
  selected: boolean;
  focused?: boolean;
}) {
  return cn(
    selected ? "bg-surface-selected" : "hover:bg-surface-hover",
    focused &&
      "group-focus-visible/grid:ring-1 group-focus-visible/grid:ring-inset group-focus-visible/grid:ring-ring",
  );
}

/** Drop-target highlight, driven by `data-drop="true"` on the row. */
const ROW_DROP_CLASS =
  "data-[drop=true]:selection-drop";

export type ListRowProps = HTMLAttributes<HTMLDivElement> & {
  /** Grid template classes shared with the matching `ListColumns`. */
  columns: string;
  selected: boolean;
  focused?: boolean;
  density?: Density;
  ref?: Ref<HTMLDivElement>;
};

/**
 * One full-width row of a list: shared column grid, divider, fills for
 * hover, selection, keyboard focus and drop. Set an explicit height through
 * `style` when a virtualizer owns row sizes.
 */
export function ListRow({
  columns,
  selected,
  focused = false,
  density,
  className,
  children,
  ...dom
}: ListRowProps) {
  const resolved = useDensity(density);
  return (
    <div
      {...dom}
      className={cn(
        "group/row select-none items-center border-b border-border/60 px-4 text-body",
        columns,
        dom.style?.height === undefined && ROW_HEIGHT[resolved],
        ROW_DROP_CLASS,
        rowStateClass({ selected, focused }),
        className,
      )}
    >
      {children}
    </div>
  );
}

/** Header row whose grid matches the rows under it. */
export function ListColumns({
  columns,
  children,
  className,
}: {
  columns: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role="row"
      className={cn(
        "h-11 shrink-0 items-center border-b px-4 text-meta font-medium text-muted-foreground",
        columns,
        className,
      )}
    >
      {children}
    </div>
  );
}

/** Column header button that sorts the list by its column. */
export function SortHeader({
  label,
  active,
  direction,
  onSort,
  firstDirection = "asc",
  className,
  ...data
}: {
  label: ReactNode;
  active: boolean;
  direction: SortDirection;
  onSort: (direction: SortDirection) => void;
  /** Direction applied when the column becomes the sort column. */
  firstDirection?: SortDirection;
  className?: string;
} & { [key: `data-${string}`]: string | undefined }) {
  const Arrow = direction === "asc" ? IconArrowUp : IconArrowDown;
  return (
    <button
      {...data}
      type="button"
      aria-sort={
        active ? (direction === "asc" ? "ascending" : "descending") : undefined
      }
      className={cn(
        "-ml-2 flex w-fit items-center gap-1 rounded-full px-2 py-1 hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        active && "text-foreground",
        className,
      )}
      onClick={() =>
        onSort(active ? (direction === "asc" ? "desc" : "asc") : firstDirection)
      }
    >
      {label}
      {active && <Arrow size={14} />}
    </button>
  );
}

/** Classes for native tables that should read like the shared list rows. */
// eslint-disable-next-line react-refresh/only-export-components
export const dataTable = {
  root: "w-full text-left text-meta",
  head: "sticky top-0 z-[1] bg-surface-raised text-caption font-medium text-muted-foreground",
  th: "px-4 py-2 font-medium",
  row: "group/row border-t border-border/60 transition-colors duration-150 hover:bg-surface-hover",
  td: "px-4 py-2 align-middle",
};
