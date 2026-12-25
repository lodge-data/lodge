import type { ReactNode } from "react";
import { IconDotsVertical, IconTrash } from "@tabler/icons-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { IconAction } from "./icon-action";
import { MENU_WIDTH } from "./menu-kit";

/**
 * Quick actions that float over a row's right edge while the row is hovered
 * or selected, so common commands never need the menu. Place it inside a
 * `relative` cell of a `ListRow`. Its fill matches the row exactly, which is
 * why the surface tokens are solid.
 */
export function RowActions({
  selected,
  children,
}: {
  selected: boolean;
  children: ReactNode;
}) {
  return (
    <div
      className={cn(
        "absolute right-full top-1/2 -translate-y-1/2 items-center gap-0.5 pl-3",
        selected
          ? "flex bg-surface-selected"
          : "hidden bg-surface-hover group-hover/row:flex",
      )}
    >
      {children}
    </div>
  );
}

/**
 * The ⋮ menu at the end of a row. `onOpen` runs before the menu renders, so
 * the caller can select the row the menu acts on.
 */
export function RowMenu({
  label,
  onOpen,
  children,
  align = "end",
}: {
  /** Accessible name, such as "More actions for Revenue.csv". */
  label: string;
  onOpen?: () => void;
  children: ReactNode;
  align?: "start" | "end";
}) {
  const { t: i18nT } = useI18n();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <IconAction
          rowAction
          label={label}
          tooltip={i18nT("More actions")}
          onPointerDown={() => onOpen?.()}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") onOpen?.();
          }}
        >
          <IconDotsVertical size={18} />
        </IconAction>
      </DropdownMenuTrigger>
      <DropdownMenuContent align={align} className={MENU_WIDTH}>
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/**
 * Remove control for a table row, revealed while the row is hovered or the
 * control has keyboard focus. The row needs the `group/row` class.
 */
export function RowRemoveAction({
  label,
  onClick,
  disabled,
}: {
  /** Accessible name and tooltip, such as "Remove Ada". */
  label: string;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <IconAction
      label={label}
      size="compact"
      tone="danger"
      disabled={disabled}
      className="opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100"
      onClick={onClick}
    >
      <IconTrash size={14} />
    </IconAction>
  );
}
