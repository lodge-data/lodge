import type { ComponentType, ReactNode } from "react";
import {
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
} from "@/components/ui/context-menu";
import {
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from "@/components/ui/dropdown-menu";

/** Width shared by row, toolbar and context menus so they read as one family. */
export const MENU_WIDTH = "w-60";

export interface MenuKit {
  Item: typeof ContextMenuItem | typeof DropdownMenuItem;
  Separator: typeof ContextMenuSeparator | typeof DropdownMenuSeparator;
  Sub: typeof ContextMenuSub | typeof DropdownMenuSub;
  SubTrigger: typeof ContextMenuSubTrigger | typeof DropdownMenuSubTrigger;
  SubContent: typeof ContextMenuSubContent | typeof DropdownMenuSubContent;
}

const CONTEXT_KIT: MenuKit = {
  Item: ContextMenuItem,
  Separator: ContextMenuSeparator,
  Sub: ContextMenuSub,
  SubTrigger: ContextMenuSubTrigger,
  SubContent: ContextMenuSubContent,
};

const DROPDOWN_KIT: MenuKit = {
  Item: DropdownMenuItem,
  Separator: DropdownMenuSeparator,
  Sub: DropdownMenuSub,
  SubTrigger: DropdownMenuSubTrigger,
  SubContent: DropdownMenuSubContent,
};

/**
 * One menu definition, rendered either inside a right-click context menu or
 * a dropdown. Radix keeps the two families separate, so a menu that appears
 * in both places picks its parts here.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function menuKit(context: boolean): MenuKit {
  return context ? CONTEXT_KIT : DROPDOWN_KIT;
}

/** Icon, label and optional keyboard hint laid out for a menu item. */
export function MenuRow({
  icon: Icon,
  label,
  hint,
}: {
  icon: ComponentType<{ size?: number; className?: string }>;
  label: ReactNode;
  hint?: string;
}) {
  return (
    <>
      <Icon size={16} className="shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {hint && <MenuHint>{hint}</MenuHint>}
    </>
  );
}

/** Keyboard shortcut shown at the end of a menu item. */
export function MenuHint({ children }: { children: ReactNode }) {
  return (
    <span className="ml-3 text-caption text-muted-foreground">{children}</span>
  );
}
