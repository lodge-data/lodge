import type { DragEvent, ReactNode } from "react";
import { IconChevronDown, IconChevronRight } from "@tabler/icons-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import { useDensity, type Density } from "./density-context";
import { MENU_WIDTH } from "./menu-kit";

const TOOLBAR = {
  compact: "min-h-10 gap-x-1 gap-y-1 px-2",
  comfortable: "min-h-16 gap-x-2 gap-y-2 px-4 pt-3",
} as const;

const TITLE = {
  compact: "text-body font-medium",
  comfortable: "text-title leading-none",
} as const;

/**
 * The control row at the top of a surface. It wraps on narrow containers
 * instead of overflowing, so it fits inside split panes.
 */
export function Toolbar({
  label,
  density,
  className,
  children,
}: {
  label: string;
  density?: Density;
  className?: string;
  children: ReactNode;
}) {
  const resolved = useDensity(density);
  return (
    <div
      role="toolbar"
      aria-label={label}
      className={cn(
        "flex shrink-0 flex-wrap items-center",
        TOOLBAR[resolved],
        className,
      )}
    >
      {children}
    </div>
  );
}

/**
 * The toolbar's trailing controls, kept together at the end of the row. When
 * the row is too narrow they wrap as one group and stay right-aligned, so no
 * single control is left alone on a line. The gap follows the toolbar's.
 */
export function ToolbarActions({ children }: { children: ReactNode }) {
  return (
    <div className="ml-auto flex shrink-0 items-center gap-x-[inherit]">
      {children}
    </div>
  );
}

/** Where a crumb can receive dropped items. */
interface CrumbDrop {
  onDrop: (event: DragEvent<HTMLElement>) => void;
}

export interface Crumb {
  id: string;
  label: string;
  /** Navigates to the crumb. Ignored on the current (last) crumb. */
  onSelect?: () => void;
  drop?: CrumbDrop;
}

const CRUMB =
  "flex max-w-56 items-center gap-1 truncate rounded-full px-3 py-1 hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring data-[drop=true]:selection-drop";

function dropHandlers(drop: CrumbDrop | undefined) {
  if (!drop) return {};
  return {
    onDragOver: (event: DragEvent<HTMLElement>) => {
      event.preventDefault();
      event.currentTarget.dataset.drop = "true";
    },
    onDragLeave: (event: DragEvent<HTMLElement>) => {
      delete event.currentTarget.dataset.drop;
    },
    onDrop: (event: DragEvent<HTMLElement>) => {
      delete event.currentTarget.dataset.drop;
      drop.onDrop(event);
    },
  };
}

/**
 * The surface title: a plain title, or a breadcrumb path whose current crumb
 * can open a menu (Drive's "New" menu on the open folder). Its flex basis is
 * the whole path, so when the row is too narrow the controls after it wrap to
 * the next line instead of squeezing the path. It does not grow, so spare
 * width goes to the controls beside it, such as search.
 */
export function Breadcrumbs({
  label,
  crumbs,
  title,
  currentMenu,
  density,
  className,
}: {
  /** Accessible name of the path, such as "Folder path". */
  label: string;
  crumbs: Crumb[];
  /** Shown when there are no crumbs. */
  title: ReactNode;
  /** Menu content opened from the current crumb. */
  currentMenu?: ReactNode;
  density?: Density;
  className?: string;
}) {
  const resolved = useDensity(density);
  const current = crumbs.at(-1);
  return (
    <nav
      aria-label={label}
      className={cn(
        "-ml-1 flex min-w-0 flex-initial items-center overflow-x-auto whitespace-nowrap [scrollbar-width:none]",
        TITLE[resolved],
        className,
      )}
    >
      {current ? (
        crumbs.map((crumb, index) =>
          crumb === current ? (
            currentMenu ? (
              <DropdownMenu key={crumb.id}>
                <DropdownMenuTrigger asChild>
                  <button
                    type="button"
                    aria-current="page"
                    className={CRUMB}
                    {...dropHandlers(crumb.drop)}
                  >
                    <span className="truncate">{crumb.label}</span>
                    <IconChevronDown size={18} className="shrink-0" />
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className={MENU_WIDTH}>
                  {currentMenu}
                </DropdownMenuContent>
              </DropdownMenu>
            ) : (
              <span
                key={crumb.id}
                aria-current="page"
                className="truncate px-3 py-1"
              >
                {crumb.label}
              </span>
            )
          ) : (
            <span
              key={crumb.id}
              className="flex shrink-0 items-center text-muted-foreground"
            >
              <button
                type="button"
                className={CRUMB}
                onClick={crumb.onSelect}
                {...dropHandlers(crumb.drop)}
              >
                {crumb.label}
              </button>
              {index < crumbs.length - 1 && (
                <IconChevronRight size={18} className="shrink-0" />
              )}
            </span>
          ),
        )
      ) : (
        <span className="px-3 py-1">{title}</span>
      )}
    </nav>
  );
}
