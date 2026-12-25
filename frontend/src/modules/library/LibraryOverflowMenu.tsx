import {
  IconAdjustments,
  IconArrowBackUp,
  IconArrowForwardUp,
  IconClipboard,
  IconKeyboard,
  IconLayoutList,
  IconLink,
  IconRefresh,
} from "@tabler/icons-react";
import {
  DropdownMenuItem,
  DropdownMenuSeparator,
} from "@/components/ui/dropdown-menu";
import { useI18n } from "@/lib/i18n";
import { LIBRARY_SHORTCUTS } from "./libraryFormat";
import type { useLibraryActions } from "./useLibraryActions";

export function LibraryOverflowMenu({
  actions,
  canWrite,
  canPaste,
  paste,
  refresh,
  toggleDensity,
  comfortable,
  onAllAssets,
  onHelp,
}: {
  actions: Pick<ReturnType<typeof useLibraryActions>, "undo" | "redo" | "busy">;
  canWrite: boolean;
  canPaste: boolean;
  paste: (shortcut?: boolean) => void;
  refresh: () => void;
  toggleDensity: () => void;
  comfortable: boolean;
  onAllAssets: () => void;
  onHelp: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <DropdownMenuItem
        onSelect={() => void actions.undo()}
        disabled={!canWrite || actions.busy}
      >
        <IconArrowBackUp size={16} className="text-muted-foreground" />
        <span className="flex-1">{i18nT("Undo")}</span>
        <span className="text-caption text-muted-foreground">
          {LIBRARY_SHORTCUTS.undo}
        </span>
      </DropdownMenuItem>
      <DropdownMenuItem
        onSelect={() => void actions.redo()}
        disabled={!canWrite || actions.busy}
      >
        <IconArrowForwardUp size={16} className="text-muted-foreground" />
        <span className="flex-1">{i18nT("Redo")}</span>
        <span className="text-caption text-muted-foreground">
          {LIBRARY_SHORTCUTS.redo}
        </span>
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem onSelect={() => paste()} disabled={!canPaste}>
        <IconClipboard size={16} className="text-muted-foreground" />
        <span className="flex-1">{i18nT("Paste")}</span>
        <span className="text-caption text-muted-foreground">
          {LIBRARY_SHORTCUTS.paste}
        </span>
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => paste(true)} disabled={!canPaste}>
        <IconLink size={16} className="text-muted-foreground" />
        {i18nT("Paste shortcut")}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem onSelect={refresh}>
        <IconRefresh size={16} className="text-muted-foreground" />
        {i18nT("Refresh")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={toggleDensity}>
        <IconAdjustments size={16} className="text-muted-foreground" />
        {comfortable ? i18nT("Compact rows") : i18nT("Comfortable rows")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={onAllAssets}>
        <IconLayoutList size={16} className="text-muted-foreground" />
        {i18nT("All assets and filters")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={onHelp}>
        <IconKeyboard size={16} className="text-muted-foreground" />
        <span className="flex-1">{i18nT("Keyboard shortcuts")}</span>
        <span className="text-caption text-muted-foreground">
          {LIBRARY_SHORTCUTS.help}
        </span>
      </DropdownMenuItem>
    </>
  );
}
