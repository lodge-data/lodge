import {
  IconBookmarkPlus,
  IconChevronDown,
  IconTrash,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { SavedView } from "./savedViews";
import { useI18n } from "@/lib/i18n";

interface SavedViewsMenuProps {
  views: SavedView[];
  onApply: (view: SavedView) => void;
  onSaveCurrent: () => void;
  onDelete: (id: string) => void;
  onOpen?: () => void;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  disabled?: boolean;
}

export function SavedViewsMenu({
  views,
  onApply,
  onSaveCurrent,
  onDelete,
  onOpen,
  open,
  onOpenChange,
  disabled,
}: SavedViewsMenuProps) {
  const { t: i18nT } = useI18n();
  return (
    <DropdownMenu
      open={open}
      onOpenChange={(nextOpen) => {
        if (nextOpen) onOpen?.();
        onOpenChange?.(nextOpen);
      }}
    >
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="xs"
          className="gap-0.5 px-1.5"
          disabled={disabled}
          data-testid="saved-views-trigger"
          aria-label={i18nT("Saved views")}
          title={i18nT("Saved views")}
        >
          <IconBookmarkPlus className="h-3.5 w-3.5" />
          <IconChevronDown className="-ml-1 h-3 w-3 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-[220px]">
        {views.length === 0 && (
          <div
            className="text-muted-foreground px-2 py-1.5 text-xs italic"
            data-testid="saved-views-empty"
          >
            {i18nT("No saved views yet.")}
          </div>
        )}
        {views.map((v) => (
          <div key={v.id} className="flex items-center gap-1">
            <DropdownMenuItem
              onSelect={() => onApply(v)}
              className="flex-1"
              data-testid={`saved-view-${v.id}`}
            >
              <span className="flex-1 truncate">{v.name}</span>
              {v.visibility === "private" && (
                <span className="text-muted-foreground/80 ml-2 shrink-0 text-caption uppercase tracking-wide">
                  {i18nT("Private")}
                </span>
              )}
            </DropdownMenuItem>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onDelete(v.id);
              }}
              className="text-muted-foreground hover:text-destructive mr-1 rounded p-1"
              aria-label={i18nT("Delete view {value0}", { value0: v.name })}
              data-testid={`saved-view-delete-${v.id}`}
            >
              <IconTrash className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
        {views.length > 0 && <DropdownMenuSeparator />}
        <DropdownMenuItem
          onSelect={onSaveCurrent}
          data-testid="saved-views-save-current"
        >
          <IconBookmarkPlus className="h-3.5 w-3.5" />
          {i18nT("Save current view…")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
